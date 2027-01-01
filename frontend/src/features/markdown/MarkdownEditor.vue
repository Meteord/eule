<script setup lang="ts">
import { ref } from "vue";
import MarkdownBody from "./MarkdownBody.vue";

withDefaults(
    defineProps<{
        modelValue: string;
        label?: string;
        errorMessages?: string | string[];
        rows?: number;
    }>(),
    {
        label: "Body",
        errorMessages: () => [],
        rows: 8
    }
);

const emit = defineEmits<{ "update:modelValue": [value: string] }>();

const tab = ref("write");
</script>

<template>
    <div data-testid="markdown-editor">
        <div class="d-flex align-center justify-space-between mb-1">
            <span class="text-body-2">{{ label }}</span>
            <v-btn-toggle v-model="tab" mandatory density="compact" variant="outlined">
                <v-btn value="write" size="small" data-testid="markdown-tab-write">Write</v-btn>
                <v-btn value="preview" size="small" data-testid="markdown-tab-preview">Preview</v-btn>
            </v-btn-toggle>
        </div>
        <v-textarea
            v-if="tab === 'write'"
            data-testid="markdown-input"
            :model-value="modelValue"
            :rows="rows"
            auto-grow
            hint="Markdown supported"
            persistent-hint
            :error-messages="errorMessages"
            class="markdown-textarea"
            @update:model-value="value => emit('update:modelValue', String(value ?? ''))"
        />
        <v-card v-else variant="outlined" class="pa-3" data-testid="markdown-preview">
            <MarkdownBody :source="modelValue" empty-text="Nothing to preview yet." />
        </v-card>
    </div>
</template>

<style scoped>
.markdown-textarea :deep(textarea) {
    font-family: monospace;
}
</style>
