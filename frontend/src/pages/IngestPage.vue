<script setup lang="ts">
import { ref } from "vue";
import type { PaperIngestOutcomeResponse, PaperStatus } from "@/api/types";
import IngestForm from "@/features/ingest/components/IngestForm.vue";
import IngestJobMonitor from "@/features/ingest/components/IngestJobMonitor.vue";
import IngestResultPanel from "@/features/ingest/components/IngestResultPanel.vue";
import PaperStatusList from "@/features/ingest/components/PaperStatusList.vue";
import UnresolvedStubSummary from "@/features/ingest/components/UnresolvedStubSummary.vue";

type PaperStatusListHandle = {
    applyStatusFilter: (status: PaperStatus | "all") => void;
};

const latestResult = ref<PaperIngestOutcomeResponse | null>(null);
const formRef = ref<InstanceType<typeof IngestForm> | null>(null);
const listRef = ref<PaperStatusListHandle | null>(null);

function onIngestSuccess(result: PaperIngestOutcomeResponse) {
    latestResult.value = result;
}

function addAnother() {
    latestResult.value = null;
    formRef.value?.reset();
}

function showUnresolvedStubs() {
    listRef.value?.applyStatusFilter("stub");
    const library = document.querySelector('[aria-label="Paper library"]');
    if (library && typeof library.scrollIntoView === "function") {
        library.scrollIntoView({ behavior: "smooth", block: "start" });
    }
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-2">Add papers</h1>
        <p class="text-medium-emphasis mb-4">
            Upload a PDF, paste a direct PDF URL or enter a DOI, arXiv or OpenAlex identifier. Ingestion runs in the background.
        </p>

        <v-alert type="info" variant="tonal" density="compact" class="mb-6" data-ingest-matching-note>
            Adding a PDF or URL without a matching exact identifier creates a new paper. Papers are matched only by exact DOI, arXiv or OpenAlex identifiers —
            never by title. To upgrade an existing stub, use the unresolved stubs shortcut below or choose <strong>Ingest this paper</strong> on its library
            row.
        </v-alert>

        <IngestForm ref="formRef" @success="onIngestSuccess" />

        <IngestResultPanel v-if="latestResult" :result="latestResult" @add-another="addAnother" />

        <IngestJobMonitor />

        <UnresolvedStubSummary @show-stubs="showUnresolvedStubs" />

        <PaperStatusList ref="listRef" />
    </section>
</template>
