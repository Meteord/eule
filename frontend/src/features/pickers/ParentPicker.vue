<script setup lang="ts">
import { computed, ref } from "vue";
import type { NoteParent } from "@/api/types";
import { usePaperOutlineQuery } from "@/features/papers/hooks";
import NotePicker from "./NotePicker.vue";
import PaperPicker from "./PaperPicker.vue";

interface ParentOption {
    type: NoteParent["type"];
    id: string;
    label: string;
}

const props = withDefaults(
    defineProps<{
        modelValue: NoteParent;
        paperId?: string;
        paperTitle?: string;
        currentLabel?: string;
        currentNoteId?: string;
        error?: string;
    }>(),
    { paperId: undefined, paperTitle: undefined, currentLabel: undefined, currentNoteId: undefined, error: undefined }
);

const emit = defineEmits<{ "update:modelValue": [value: NoteParent] }>();

const showPaperSearch = ref(false);
const showNoteSearch = ref(false);

const outlineQuery = usePaperOutlineQuery(
    () => props.paperId ?? "",
    computed(() => Boolean(props.paperId))
);

const options = computed<ParentOption[]>(() => {
    const result: ParentOption[] = [];
    if (props.paperId) {
        result.push({
            type: "paper",
            id: props.paperId,
            label: `Paper${props.paperTitle ? `: ${props.paperTitle}` : ""}`
        });
    }
    const outline = outlineQuery.data.value;
    if (outline) {
        for (const section of outline.sections) {
            result.push({ type: "section", id: section.id, label: `Section: ${section.title || section.kind}` });
        }
        for (const figure of outline.figures) {
            result.push({
                type: "figure",
                id: figure.id,
                label: `Figure: ${figure.label || figure.caption || figure.id}`
            });
        }
    }
    const current = props.modelValue;
    if (current.id && !result.some(option => option.type === current.type && option.id === current.id)) {
        result.unshift({
            type: current.type,
            id: current.id,
            label: props.currentLabel || `${current.type}: ${current.id}`
        });
    }
    return result;
});

function isSelected(option: ParentOption): boolean {
    return option.type === props.modelValue.type && option.id === props.modelValue.id;
}

function selectOption(option: ParentOption) {
    emit("update:modelValue", { type: option.type, id: option.id });
}

function selectPaper(paper: { id: string }) {
    emit("update:modelValue", { type: "paper", id: paper.id });
    showPaperSearch.value = false;
}

function selectNote(note: { id: string }) {
    emit("update:modelValue", { type: "note", id: note.id });
    showNoteSearch.value = false;
}
</script>

<template>
    <div data-testid="parent-picker">
        <div class="d-flex flex-wrap ga-2 mb-2">
            <v-btn
                v-for="option in options"
                :key="`${option.type}:${option.id}`"
                size="small"
                :variant="isSelected(option) ? 'flat' : 'outlined'"
                :color="isSelected(option) ? 'primary' : undefined"
                :data-testid="`parent-option-${option.type}-${option.id}`"
                @click="selectOption(option)"
            >
                {{ option.label }}
            </v-btn>
        </div>
        <div v-if="outlineQuery.isError.value && paperId" class="text-caption text-warning mb-1">
            Could not load this paper's anchors; you can still search below.
        </div>
        <div class="d-flex flex-wrap ga-2">
            <v-btn size="small" variant="text" data-testid="search-paper-parent" @click="showPaperSearch = !showPaperSearch">Search papers…</v-btn>
            <v-btn size="small" variant="text" data-testid="search-note-parent" @click="showNoteSearch = !showNoteSearch">Search notes…</v-btn>
        </div>
        <div v-if="showPaperSearch" class="mt-2">
            <PaperPicker label="Search papers for parent" @select="selectPaper" />
        </div>
        <div v-if="showNoteSearch" class="mt-2">
            <NotePicker label="Search notes for parent" :exclude-ids="currentNoteId ? [currentNoteId] : []" @select="selectNote" />
        </div>
        <div v-if="error" class="text-caption text-error mt-1" data-testid="parent-error">{{ error }}</div>
    </div>
</template>
