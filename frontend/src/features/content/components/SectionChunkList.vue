<script setup lang="ts">
import { computed } from "vue";
import type { SectionChunk } from "@/api/types";
import { describeChunks } from "../chunkSpans";

const props = defineProps<{
    chunks: SectionChunk[];
}>();

const described = computed(() => describeChunks(props.chunks));

const summary = computed(() => {
    const tokens = props.chunks.map(chunk => chunk.token_count);
    const minTokens = Math.min(...tokens);
    const maxTokens = Math.max(...tokens);
    const tokenLabel = minTokens === maxTokens ? `${minTokens} tokens` : `${minTokens}–${maxTokens} tokens`;
    const totalChars = props.chunks.reduce((total, chunk) => total + (chunk.char_end - chunk.char_start), 0);
    const chunkLabel = `${props.chunks.length} chunk${props.chunks.length === 1 ? "" : "s"}`;
    return `${chunkLabel} · ${tokenLabel} · ${totalChars} chars spanned`;
});

function gapLabel(chars: number): string {
    return `${chars} whitespace character${chars === 1 ? "" : "s"} between chunks`;
}
</script>

<template>
    <div data-testid="section-chunks">
        <p class="text-caption text-medium-emphasis mb-2" data-testid="chunks-summary">{{ summary }}</p>
        <div class="d-flex flex-column ga-3">
            <v-card v-for="(entry, index) in described" :key="entry.chunk.id" variant="outlined" data-testid="chunk-card">
                <v-card-text class="pa-3">
                    <div class="d-flex align-center flex-wrap ga-2 mb-2">
                        <span class="text-body-2 font-weight-medium" data-testid="chunk-position"> Chunk {{ index + 1 }} of {{ described.length }} </span>
                        <v-chip size="x-small" variant="tonal" data-testid="chunk-tokens">{{ entry.chunk.token_count }} tokens</v-chip>
                        <v-chip size="x-small" variant="outlined" data-testid="chunk-span">[{{ entry.chunk.char_start }}, {{ entry.chunk.char_end }})</v-chip>
                        <v-chip v-if="index > 0 && entry.overlapChars > 0" size="x-small" variant="tonal" color="warning" data-testid="chunk-overlap">
                            {{ entry.overlapChars }} chars overlap with previous
                        </v-chip>
                        <v-chip v-else-if="index > 0" size="x-small" variant="outlined" data-testid="chunk-no-overlap"> No overlap with previous </v-chip>
                    </div>
                    <p v-if="index > 0 && entry.gapChars > 0" class="text-caption text-medium-emphasis mb-2" data-testid="chunk-gap">
                        <v-icon size="x-small" icon="mdi-dots-horizontal" aria-hidden="true" />
                        {{ gapLabel(entry.gapChars) }}
                    </p>
                    <p class="text-body-2 mb-0" style="white-space: pre-wrap" data-testid="chunk-text">
                        <span
                            v-for="(segment, segmentIndex) in entry.segments"
                            :key="segmentIndex"
                            :class="segment.overlap ? 'chunk-overlap-highlight' : undefined"
                            :data-testid="segment.overlap ? 'chunk-overlap-text' : undefined"
                            >{{ segment.text }}</span
                        >
                    </p>
                </v-card-text>
            </v-card>
        </div>
    </div>
</template>

<style scoped>
.chunk-overlap-highlight {
    background-color: rgba(var(--v-theme-warning), 0.22);
    border-radius: 2px;
    color: inherit;
}
</style>
