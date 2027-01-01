<script setup lang="ts">
import { computed } from "vue";
import type { CategoryTreeNode, Paper } from "@/api/types";
import CategoryChips from "./CategoryChips.vue";
import PaperIdentifiers from "./PaperIdentifiers.vue";
import PaperPdfButton from "./PaperPdfButton.vue";
import PaperRatingControl from "./PaperRatingControl.vue";

const props = withDefaults(
    defineProps<{
        paper: Paper;
        categories: CategoryTreeNode[];
        ratingPending?: boolean;
    }>(),
    { ratingPending: false }
);

const emit = defineEmits<{
    rate: [value: 1 | 2 | 3 | 4 | 5];
    edit: [];
    ingest: [];
}>();

const ingestLabel = computed(() => (props.paper.status === "failed" ? "Change source" : "Ingest this paper"));

const statusColor = computed(() => {
    switch (props.paper.status) {
        case "ready":
            return "success";
        case "failed":
            return "error";
        case "stub":
            return "grey";
        default:
            return "info";
    }
});

const metaLine = computed(() => {
    const parts: string[] = [];
    if (props.paper.venue) parts.push(props.paper.venue);
    if (props.paper.year !== null) parts.push(String(props.paper.year));
    return parts.join(" · ");
});
</script>

<template>
    <v-card variant="outlined" class="mb-4" data-testid="paper-header">
        <v-card-text>
            <div class="d-flex align-start justify-space-between flex-wrap ga-3">
                <h1 class="text-h5 mb-0">{{ paper.title || "Untitled paper" }}</h1>
                <v-chip :color="statusColor" size="small" variant="flat" data-testid="paper-status">{{ paper.status }}</v-chip>
            </div>

            <p v-if="paper.authors && paper.authors.length > 0" class="text-body-1 mt-2 mb-0" data-testid="paper-authors">
                {{ paper.authors.map(author => author.name).join(", ") }}
            </p>
            <p v-if="metaLine" class="text-body-2 text-medium-emphasis mt-1 mb-0">{{ metaLine }}</p>

            <PaperIdentifiers :paper="paper" />
            <CategoryChips :category-ids="paper.category_ids" :categories="categories" :target="{ type: 'paper', id: paper.id }" />

            <v-alert v-if="paper.ingest_error" type="error" variant="tonal" density="compact" class="mt-3"> Ingestion error: {{ paper.ingest_error }} </v-alert>

            <div class="mt-4">
                <h2 class="text-subtitle-1 mb-1">Abstract</h2>
                <p v-if="paper.abstract" class="text-body-2 mb-0" style="white-space: pre-wrap">{{ paper.abstract }}</p>
                <p v-else class="text-body-2 text-medium-emphasis mb-0">No abstract available.</p>
            </div>

            <div class="d-flex flex-wrap align-center ga-3 mt-4">
                <v-btn
                    v-if="paper.status === 'stub' || paper.status === 'failed'"
                    color="primary"
                    prepend-icon="mdi-tray-arrow-down"
                    data-testid="ingest-paper-action"
                    @click="emit('ingest')"
                >
                    {{ ingestLabel }}
                </v-btn>
                <PaperRatingControl :rating="paper.rating" :pending="ratingPending" @set="value => emit('rate', value)" />
                <v-btn variant="outlined" prepend-icon="mdi-pencil" data-testid="edit-metadata" @click="emit('edit')">Edit metadata</v-btn>
                <PaperPdfButton :paper-id="paper.id" :has-pdf="paper.has_pdf" />
                <v-btn variant="text" prepend-icon="mdi-magnify" :to="{ name: 'search', query: { paper_id: paper.id } }"> Search within this paper </v-btn>
            </div>
        </v-card-text>
    </v-card>
</template>
