<script setup lang="ts">
import { ref } from "vue";
import type { NoteLink, NoteLinkType } from "@/api/types";
import NoteLabel from "./NoteLabel.vue";
import NotePicker from "./NotePicker.vue";

const LINK_TYPES: NoteLinkType[] = ["SUPPORTS", "CONTRADICTS", "REFINES", "RELATED_TO"];
const LINK_TYPE_ITEMS = LINK_TYPES.map(type => ({ title: type, value: type }));

const props = withDefaults(
    defineProps<{
        modelValue: NoteLink[];
        currentNoteId?: string;
        error?: string;
    }>(),
    { currentNoteId: undefined, error: undefined }
);

const emit = defineEmits<{ "update:modelValue": [value: NoteLink[]] }>();

const adding = ref(false);
const newType = ref<NoteLinkType>("RELATED_TO");
const localError = ref("");

function updateNote(index: number, noteId: string) {
    emit(
        "update:modelValue",
        props.modelValue.map((link, i) => (i === index ? { ...link, note_id: noteId } : link))
    );
}

function updateType(index: number, type: NoteLinkType) {
    emit(
        "update:modelValue",
        props.modelValue.map((link, i) => (i === index ? { ...link, type } : link))
    );
}

function remove(index: number) {
    emit(
        "update:modelValue",
        props.modelValue.filter((_, i) => i !== index)
    );
}

function onSelect(note: { id: string; title: string }) {
    localError.value = "";
    if (props.currentNoteId && note.id === props.currentNoteId) {
        localError.value = "A note cannot link to itself.";
        return;
    }
    if (props.modelValue.some(link => link.type === newType.value && link.note_id === note.id)) {
        localError.value = "That link already exists.";
        return;
    }
    emit("update:modelValue", [...props.modelValue, { type: newType.value, note_id: note.id }]);
    adding.value = false;
}
</script>

<template>
    <div data-testid="links-editor">
        <div v-if="modelValue.length > 0" class="d-flex flex-column ga-2 mb-2">
            <div v-for="(link, index) in modelValue" :key="`${index}-${link.type}-${link.note_id}`" class="d-flex align-center ga-2 flex-wrap">
                <v-select
                    :model-value="link.type"
                    :items="LINK_TYPE_ITEMS"
                    density="compact"
                    variant="outlined"
                    hide-details
                    style="max-width: 180px"
                    :data-testid="`link-type-${index}`"
                    @update:model-value="value => updateType(index, value as NoteLinkType)"
                />
                <NotePicker
                    :exclude-ids="currentNoteId ? [currentNoteId] : []"
                    label="Linked note"
                    class="flex-grow-1"
                    @select="note => updateNote(index, note.id)"
                />
                <NoteLabel :id="link.note_id" />
                <v-btn icon size="small" variant="text" :aria-label="`Remove link to ${link.note_id}`" @click="remove(index)">
                    <v-icon>mdi-close</v-icon>
                </v-btn>
            </div>
        </div>
        <span v-else class="text-body-2 text-medium-emphasis">No linked notes.</span>

        <v-btn variant="outlined" size="small" prepend-icon="mdi-plus" class="mt-2" data-testid="add-link" @click="adding = !adding">Add link</v-btn>
        <div v-if="adding" class="mt-2 d-flex flex-column ga-2">
            <v-select
                v-model="newType"
                :items="LINK_TYPE_ITEMS"
                label="Link type"
                density="compact"
                variant="outlined"
                hide-details
                data-testid="new-link-type"
            />
            <NotePicker :exclude-ids="currentNoteId ? [currentNoteId] : []" label="Search notes to link" @select="onSelect" />
        </div>
        <div v-if="localError || error" class="text-caption text-error mt-1" data-testid="links-error">{{ localError || error }}</div>
    </div>
</template>
