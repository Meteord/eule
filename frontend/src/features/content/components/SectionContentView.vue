<script setup lang="ts">
import { computed, ref, watch } from "vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { SectionResponse } from "@/api/types";
import SectionChunkList from "./SectionChunkList.vue";

type SectionViewMode = "text" | "chunks";

const props = withDefaults(
    defineProps<{
        section: SectionResponse | null;
        loading?: boolean;
        error?: unknown | null;
    }>(),
    { loading: false }
);

const emit = defineEmits<{ retry: [] }>();

const viewMode = ref<SectionViewMode>("text");
const hasChunks = computed(() => (props.section?.chunks.length ?? 0) > 0);
const effectiveViewMode = computed<SectionViewMode>(() => (hasChunks.value ? viewMode.value : "text"));

watch(
    () => props.section?.id,
    () => {
        viewMode.value = "text";
    }
);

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
                <v-btn-toggle
                    v-if="hasChunks"
                    v-model="viewMode"
                    mandatory
                    divided
                    density="compact"
                    variant="outlined"
                    color="primary"
                    class="ml-sm-auto"
                    aria-label="Section view mode"
                    data-testid="section-view-toggle"
                >
                    <v-btn value="text" type="button" size="small" data-testid="section-view-text">Text</v-btn>
                    <v-btn value="chunks" type="button" size="small" data-testid="section-view-chunks">Chunks</v-btn>
                </v-btn-toggle>
            </div>
            <div v-if="effectiveViewMode === 'text'" data-testid="section-text">
                <p v-if="paragraphs.length === 0" class="text-body-2 text-medium-emphasis">This section has no text.</p>
                <p v-for="(paragraph, index) in paragraphs" :key="index" class="text-body-1 mb-3" style="white-space: pre-wrap">{{ paragraph }}</p>
            </div>
            <SectionChunkList v-else :chunks="section.chunks" />
        </div>
    </div>
</template>
