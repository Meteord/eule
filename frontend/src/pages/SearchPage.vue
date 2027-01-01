<script setup lang="ts">
import { usePapers } from "@/api/hooks/papers";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { Paper } from "@/api/types";

const { data, isPending, isError, error, refetch } = usePapers({ limit: 5, offset: 0 });

function paperSubtitle(paper: Paper): string {
    const parts = [];
    if (paper.year !== null) parts.push(String(paper.year));
    if (paper.venue) parts.push(paper.venue);
    if (paper.status !== "ready") parts.push(paper.status);
    return parts.join(" · ");
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-2">Search</h1>
        <p class="text-medium-emphasis mb-6">Full search controls and ranked results for papers, notes and figures arrive in #71.</p>
        <v-card title="Recent papers" variant="outlined">
            <v-card-text>
                <LoadingState v-if="isPending" label="Loading papers..." />
                <ErrorState v-else-if="isError" :error="error" retryable @retry="refetch()" />
                <EmptyState v-else-if="!data || data.items.length === 0" title="No papers yet" description="Add a paper from the Ingest page to see it here.">
                    <v-btn color="primary" :to="{ name: 'ingest' }">Go to Ingest</v-btn>
                </EmptyState>
                <v-list v-else density="comfortable">
                    <v-list-item
                        v-for="paper in data.items"
                        :key="paper.id"
                        :to="{ name: 'paper-detail', params: { id: paper.id } }"
                        :title="paper.title ?? 'Untitled paper'"
                        :subtitle="paperSubtitle(paper) || undefined"
                    />
                </v-list>
            </v-card-text>
        </v-card>
    </section>
</template>
