<script setup lang="ts">
import { ref } from "vue";
import PaperLabel from "./PaperLabel.vue";
import PaperPicker from "./PaperPicker.vue";

const props = withDefaults(
    defineProps<{
        modelValue: string[];
        error?: string;
    }>(),
    { error: undefined }
);

const emit = defineEmits<{ "update:modelValue": [value: string[]] }>();

const adding = ref(false);

function onSelect(paper: { id: string; title: string }) {
    if (props.modelValue.includes(paper.id)) {
        adding.value = false;
        return;
    }
    emit("update:modelValue", [...props.modelValue, paper.id]);
    adding.value = false;
}

function remove(id: string) {
    emit(
        "update:modelValue",
        props.modelValue.filter(item => item !== id)
    );
}
</script>

<template>
    <div data-testid="citation-picker">
        <div class="d-flex flex-wrap ga-2 mb-2">
            <v-chip v-for="id in modelValue" :key="id" closable size="small" :data-testid="`citation-chip-${id}`" @click:close="remove(id)">
                <PaperLabel :id="id" />
            </v-chip>
            <span v-if="modelValue.length === 0" class="text-body-2 text-medium-emphasis">No citations selected.</span>
        </div>
        <v-btn variant="outlined" size="small" prepend-icon="mdi-plus" data-testid="add-citation" @click="adding = !adding">Add citation</v-btn>
        <div v-if="adding" class="mt-2">
            <PaperPicker :exclude-ids="modelValue" label="Search papers to cite" @select="onSelect" />
        </div>
        <div v-if="error" class="text-caption text-error mt-1" data-testid="citations-error">{{ error }}</div>
    </div>
</template>
