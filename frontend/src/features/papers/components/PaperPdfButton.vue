<script setup lang="ts">
import { computed } from "vue";
import { apiUrl, formatApiError } from "@/api/client";
import { usePaperPdfHeadQuery } from "../hooks";

const props = defineProps<{
    paperId: string;
    hasPdf: boolean;
}>();

const pdfQuery = usePaperPdfHeadQuery(
    () => props.paperId,
    () => props.hasPdf
);

const pdfHref = computed(() => apiUrl(`/papers/${encodeURIComponent(props.paperId)}/pdf`));
</script>

<template>
    <div class="d-flex flex-column ga-1" data-testid="paper-pdf">
        <template v-if="!hasPdf">
            <v-btn variant="outlined" disabled prepend-icon="mdi-file-pdf-box">No PDF available</v-btn>
        </template>
        <template v-else-if="pdfQuery.isPending.value">
            <v-btn variant="outlined" loading disabled prepend-icon="mdi-file-pdf-box">Checking PDF...</v-btn>
        </template>
        <template v-else-if="pdfQuery.isError.value">
            <v-alert type="error" variant="tonal" density="compact" class="py-1">
                <div class="d-flex align-center ga-2 flex-wrap">
                    <span class="text-body-2">{{ formatApiError(pdfQuery.error.value) }}</span>
                    <v-btn size="small" variant="text" color="error" @click="pdfQuery.refetch()">Retry</v-btn>
                </div>
            </v-alert>
        </template>
        <template v-else>
            <v-btn :href="pdfHref" target="_blank" rel="noopener noreferrer" color="primary" variant="tonal" prepend-icon="mdi-file-pdf-box"> Open PDF </v-btn>
        </template>
    </div>
</template>
