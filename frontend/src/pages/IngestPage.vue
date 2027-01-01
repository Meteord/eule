<script setup lang="ts">
import { ref } from "vue";
import type { PaperIngestResponse } from "@/api/types";
import IngestForm from "@/features/ingest/components/IngestForm.vue";
import IngestJobMonitor from "@/features/ingest/components/IngestJobMonitor.vue";
import IngestResultPanel from "@/features/ingest/components/IngestResultPanel.vue";
import PaperStatusList from "@/features/ingest/components/PaperStatusList.vue";

const latestResult = ref<PaperIngestResponse | null>(null);
const formRef = ref<InstanceType<typeof IngestForm> | null>(null);

function onIngestSuccess(result: PaperIngestResponse) {
    latestResult.value = result;
}

function addAnother() {
    latestResult.value = null;
    formRef.value?.reset();
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-2">Add papers</h1>
        <p class="text-medium-emphasis mb-6">
            Upload a PDF, paste a direct PDF URL or enter a DOI, arXiv or OpenAlex identifier. Ingestion runs in the background.
        </p>

        <IngestForm ref="formRef" @success="onIngestSuccess" />

        <IngestResultPanel v-if="latestResult" :result="latestResult" @add-another="addAnother" />

        <IngestJobMonitor />

        <PaperStatusList />
    </section>
</template>
