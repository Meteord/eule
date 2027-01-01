<script setup lang="ts">
import { computed } from "vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { SectionResponse } from "@/api/types";

const props = withDefaults(
    defineProps<{
        section: SectionResponse | null;
        loading?: boolean;
        error?: unknown | null;
    }>(),
    { loading: false }
);

const emit = defineEmits<{ retry: [] }>();

const paragraphs = computed(() => {
    if (!props.section) return [];
    return props.section.text
        .split(/\n{2,}/)
        .map(paragraph => paragraph.trim())
        .filter(paragraph => paragraph.length > 0);
});
</script>

<template>
    <div data-testid="section-content">
        <LoadingState v-if="loading" label="Loading section..." />
        <ErrorState v-else-if="error" :error="error" title="Could not load section" retryable @retry="emit('retry')" />
        <div v-else-if="section">
            <div class="d-flex align-center flex-wrap ga-2 mb-3">
                <h2 class="text-h6 mb-0">{{ section.title }}</h2>
                <v-chip size="x-small" variant="outlined">{{ section.kind }}</v-chip>
            </div>
            <p v-if="paragraphs.length === 0" class="text-body-2 text-medium-emphasis">This section has no text.</p>
            <p v-for="(paragraph, index) in paragraphs" :key="index" class="text-body-1 mb-3" style="white-space: pre-wrap">{{ paragraph }}</p>
        </div>
    </div>
</template>
