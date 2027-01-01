<script setup lang="ts">
import { computed } from "vue";
import type { PaperStatus } from "@/api/types";
import { paperStatusColor } from "@/features/ingest/validation";

const props = withDefaults(
    defineProps<{
        status: PaperStatus;
        hasPdf?: boolean | null;
    }>(),
    {
        hasPdf: null
    }
);

const LABELS: Record<PaperStatus, string> = {
    stub: "Stub",
    queued: "Queued",
    fetching: "Fetching",
    parsing: "Parsing",
    embedding: "Embedding",
    ready: "Ready",
    failed: "Failed"
};

const label = computed(() => LABELS[props.status]);
const color = computed(() => paperStatusColor(props.status));
const metadataOnly = computed(() => props.status === "ready" && props.hasPdf === false);
const icon = computed(() => {
    if (props.status !== "ready") return undefined;
    if (props.hasPdf === true) return "mdi-file-pdf-box";
    if (props.hasPdf === false) return "mdi-text-box-outline";
    return undefined;
});
</script>

<template>
    <span class="d-inline-flex align-center ga-1 flex-wrap">
        <v-chip :color="color" size="small" variant="tonal" :prepend-icon="icon" data-status-chip>{{ label }}</v-chip>
        <v-chip v-if="metadataOnly" size="small" variant="outlined" prepend-icon="mdi-file-outline" data-metadata-only>Metadata only</v-chip>
    </span>
</template>
