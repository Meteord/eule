<script setup lang="ts">
import { ref } from "vue";
import { formatBytes, validateFile } from "../validation";

const props = withDefaults(
    defineProps<{
        modelValue: File | null;
        disabled?: boolean;
        error?: string | null;
    }>(),
    {
        disabled: false,
        error: null
    }
);

const emit = defineEmits<{
    "update:modelValue": [file: File | null];
    reject: [message: string];
}>();

const inputRef = ref<HTMLInputElement | null>(null);
const dragging = ref(false);

function openPicker() {
    if (props.disabled) return;
    inputRef.value?.click();
}

function handleFiles(files: FileList | File[] | null | undefined) {
    if (props.disabled || !files) return;
    const list = Array.from(files);
    if (list.length === 0) return;
    if (list.length > 1) {
        emit("reject", "Only one PDF can be uploaded at a time");
        return;
    }
    const file = list[0];
    const error = validateFile(file);
    if (error) {
        emit("reject", error);
        return;
    }
    emit("update:modelValue", file);
}

function onInputChange(event: Event) {
    const input = event.target as HTMLInputElement;
    handleFiles(input.files);
    input.value = "";
}

function onDragEnter(event: DragEvent) {
    if (props.disabled) return;
    event.preventDefault();
    dragging.value = true;
}

function onDragOver(event: DragEvent) {
    if (props.disabled) return;
    event.preventDefault();
    dragging.value = true;
}

function onDragLeave(event: DragEvent) {
    if (props.disabled) return;
    event.preventDefault();
    dragging.value = false;
}

function onDrop(event: DragEvent) {
    if (props.disabled) return;
    event.preventDefault();
    dragging.value = false;
    handleFiles(event.dataTransfer?.files);
}

function clear() {
    if (props.disabled) return;
    emit("update:modelValue", null);
}
</script>

<template>
    <div>
        <input ref="inputRef" type="file" accept=".pdf,application/pdf" class="d-none" :disabled="disabled" data-file-input @change="onInputChange" />
        <div
            class="file-drop-zone pa-6 text-center rounded border"
            :class="{ 'file-drop-zone--dragging': dragging, 'file-drop-zone--disabled': disabled }"
            :role="disabled ? undefined : 'button'"
            :tabindex="disabled ? -1 : 0"
            :aria-disabled="disabled"
            data-drop-zone
            @click="openPicker"
            @keydown.enter.prevent="openPicker"
            @keydown.space.prevent="openPicker"
            @dragenter="onDragEnter"
            @dragover="onDragOver"
            @dragleave="onDragLeave"
            @drop="onDrop"
        >
            <v-icon icon="mdi-file-upload-outline" size="40" class="mb-2 text-medium-emphasis" />
            <div class="text-body-1 font-weight-medium">Drop a PDF here or choose a file</div>
            <div class="text-caption text-medium-emphasis mt-1">One PDF file at a time</div>
            <v-btn class="mt-3" variant="tonal" color="primary" :disabled="disabled" @click.stop="openPicker">Choose PDF</v-btn>
        </div>
        <div v-if="modelValue" class="d-flex align-center ga-2 mt-2" data-selected-file>
            <v-icon icon="mdi-file-pdf-box" color="error" />
            <span class="text-body-2">{{ modelValue.name }}</span>
            <span class="text-caption text-medium-emphasis">({{ formatBytes(modelValue.size) }})</span>
            <v-btn icon="mdi-close" size="x-small" variant="text" :disabled="disabled" aria-label="Remove selected file" @click.stop="clear" />
        </div>
        <div v-if="error" class="text-error text-caption mt-2" role="alert">{{ error }}</div>
    </div>
</template>

<style scoped>
.file-drop-zone {
    border-color: rgba(0, 0, 0, 0.23);
    border-style: dashed !important;
    cursor: pointer;
    transition:
        background-color 0.15s ease,
        border-color 0.15s ease;
}

.file-drop-zone--dragging {
    background-color: rgba(140, 90, 22, 0.08);
    border-color: rgb(var(--v-theme-primary)) !important;
}

.file-drop-zone--disabled {
    cursor: not-allowed;
    opacity: 0.6;
}
</style>
