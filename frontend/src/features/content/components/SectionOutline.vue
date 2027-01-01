<script setup lang="ts">
import type { OutlineSection } from "@/api/types";

defineProps<{
    sections: OutlineSection[];
    activeId: string | null;
}>();

const emit = defineEmits<{ select: [id: string] }>();

function chunkCountLabel(count: number): string {
    return `${count} chunk${count === 1 ? "" : "s"}`;
}

const CHUNK_HINT = "Chunks are the retrieval units matched by search within a section.";
</script>

<template>
    <div data-testid="section-outline">
        <h2 class="text-subtitle-1 mb-2">Outline</h2>
        <div v-if="sections.length === 0" class="text-body-2 text-medium-emphasis">No sections in the outline.</div>
        <v-list v-else density="compact" class="pa-0">
            <v-list-item
                v-for="section in sections"
                :key="section.id"
                :active="section.id === activeId"
                :data-testid="`outline-section-${section.id}`"
                rounded="lg"
                @click="emit('select', section.id)"
            >
                <v-list-item-title class="text-body-2 font-weight-medium">{{ section.title }}</v-list-item-title>
                <v-list-item-subtitle class="text-caption">
                    {{ section.kind }} ·
                    <v-tooltip location="top" :text="CHUNK_HINT">
                        <template #activator="{ props: activatorProps }">
                            <span
                                v-bind="activatorProps"
                                class="chunk-count-hint"
                                tabindex="0"
                                :aria-label="`${chunkCountLabel(section.chunk_count)}. ${CHUNK_HINT}`"
                                :data-testid="`outline-chunk-count-${section.id}`"
                            >
                                {{ chunkCountLabel(section.chunk_count) }}
                                <v-icon size="x-small" icon="mdi-information-outline" aria-hidden="true" />
                            </span>
                        </template>
                    </v-tooltip>
                </v-list-item-subtitle>
            </v-list-item>
        </v-list>
    </div>
</template>

<style scoped>
.chunk-count-hint {
    cursor: help;
}
</style>
