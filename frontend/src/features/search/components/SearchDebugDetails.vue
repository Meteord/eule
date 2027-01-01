<script setup lang="ts">
import type { SearchHit } from "@/api/types";

defineProps<{ hit: SearchHit }>();

function formatScore(value: number): string {
    return Number.isFinite(value) ? value.toFixed(4) : String(value);
}
</script>

<template>
    <v-sheet v-if="hit.debug" class="mt-3 pa-3" color="grey-lighten-4" rounded>
        <div class="text-caption font-weight-medium mb-1">Debug — fused score {{ formatScore(hit.score) }}</div>
        <div v-if="hit.debug.sources.length === 0" class="text-caption text-medium-emphasis">No source contributions recorded.</div>
        <v-table v-else density="compact" class="bg-transparent">
            <thead>
                <tr>
                    <th>Source</th>
                    <th>Rank</th>
                    <th>Score</th>
                    <th>RRF</th>
                </tr>
            </thead>
            <tbody>
                <tr v-for="(source, index) in hit.debug.sources" :key="`${source.source}-${index}`">
                    <td>{{ source.source }}</td>
                    <td>{{ source.rank }}</td>
                    <td>{{ formatScore(source.score) }}</td>
                    <td>{{ formatScore(source.rrf_score) }}</td>
                </tr>
            </tbody>
        </v-table>
    </v-sheet>
</template>
