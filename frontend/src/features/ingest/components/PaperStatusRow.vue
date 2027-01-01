<script setup lang="ts">
import { computed, ref } from "vue";
import { useQueryClient } from "@tanstack/vue-query";
import { formatApiError, isNotFound } from "@/api/client";
import { useReingestPaper } from "@/api/hooks/ingest";
import { useJob } from "@/api/jobs";
import { papersKeys } from "@/api/queryKeys";
import type { Paper } from "@/api/types";
import PaperStatusChip from "@/components/PaperStatusChip.vue";
import { useIngestJobs } from "../useIngestJobs";
import { formatTimestamp, isActiveJobState, isActivePaperStatus, jobStateColor, paperDisplayTitle } from "../validation";
import TargetedIngestDialog from "./TargetedIngestDialog.vue";

const props = defineProps<{ paper: Paper }>();

const registry = useIngestJobs();
const queryClient = useQueryClient();
const { mutateAsync: reingest, isPending } = useReingestPaper();

const showConfirm = ref(false);
const ingestOpen = ref(false);
const rowError = ref<string | null>(null);

const tracked = computed(() => registry.trackedJobForPaper(props.paper.id));
const jobId = computed(() => registry.jobIdForPaper(props.paper.id));

const polling = computed(() => {
    const entry = tracked.value;
    if (!entry || entry.jobId !== jobId.value || entry.missing) return false;
    return entry.state === null || isActiveJobState(entry.state);
});

const jobQuery = useJob(() => jobId.value ?? "", { poll: polling });
const job = computed(() => jobQuery.data.value);
const jobError = computed(() => jobQuery.error.value);

const title = computed(() => paperDisplayTitle(props.paper));
const canRetry = computed(() => props.paper.status === "failed" || props.paper.status === "ready");
const retryLabel = computed(() => (props.paper.status === "ready" ? "Re-ingest" : "Retry"));
const canTargetIngest = computed(() => (props.paper.status === "stub" || props.paper.status === "failed") && !polling.value);
const ingestActionLabel = computed(() => (props.paper.status === "failed" ? "Change source" : "Ingest this paper"));
const sourceUrl = computed(() => {
    const value = props.paper.external_ids?.source_url;
    return typeof value === "string" ? value : null;
});
const activeWithoutJob = computed(() => isActivePaperStatus(props.paper.status) && !jobId.value);
const jobErrorType = computed(() => (props.paper.status === "ready" || job.value?.state === "retrying" ? "warning" : "error"));
const showJobLastError = computed(() => Boolean(job.value?.last_error) && job.value?.last_error !== props.paper.ingest_error);

async function runReingest() {
    if (isPending.value) return;
    rowError.value = null;
    try {
        await reingest(props.paper.id);
    } catch (error) {
        if (isNotFound(error)) {
            rowError.value = "Paper not found";
            void queryClient.invalidateQueries({ queryKey: papersKeys.lists() });
        } else {
            rowError.value = formatApiError(error);
        }
    }
}

function onRetryClick() {
    if (isPending.value) return;
    if (props.paper.status === "ready") {
        showConfirm.value = true;
    } else {
        void runReingest();
    }
}

function confirmReingest() {
    showConfirm.value = false;
    void runReingest();
}
</script>

<template>
    <v-card variant="outlined" class="pa-4" :data-paper-row="paper.id">
        <div class="d-flex flex-wrap align-start ga-3">
            <div class="flex-grow-1 min-width-0">
                <router-link :to="{ name: 'paper-detail', params: { id: paper.id } }" class="text-subtitle-1 font-weight-medium text-decoration-none">
                    {{ title }}
                </router-link>
                <div class="d-flex flex-wrap align-center ga-2 mt-1">
                    <PaperStatusChip :status="paper.status" :has-pdf="paper.has_pdf" />
                    <span v-if="paper.source" class="text-caption text-medium-emphasis">Source: {{ paper.source }}</span>
                    <span v-if="paper.year !== null" class="text-caption text-medium-emphasis">Year: {{ paper.year }}</span>
                    <span v-if="paper.venue" class="text-caption text-medium-emphasis">Venue: {{ paper.venue }}</span>
                </div>
                <div class="text-caption text-medium-emphasis mt-1 d-flex flex-wrap ga-3">
                    <span v-if="paper.doi">DOI: {{ paper.doi }}</span>
                    <span v-if="paper.arxiv_id">arXiv: {{ paper.arxiv_id }}</span>
                    <span v-if="paper.openalex_id">OpenAlex: {{ paper.openalex_id }}</span>
                    <span v-if="sourceUrl">URL: {{ sourceUrl }}</span>
                </div>
                <div class="text-caption text-medium-emphasis mt-1">
                    Created {{ formatTimestamp(paper.created_at) }} · Updated {{ formatTimestamp(paper.updated_at) }}
                </div>
            </div>
            <div class="d-flex flex-wrap align-center ga-2">
                <v-btn
                    v-if="canTargetIngest"
                    color="primary"
                    variant="tonal"
                    size="small"
                    type="button"
                    prepend-icon="mdi-tray-arrow-down"
                    data-testid="ingest-paper-action"
                    data-row-ingest-action
                    @click="ingestOpen = true"
                >
                    {{ ingestActionLabel }}
                </v-btn>
                <v-btn v-if="canRetry" variant="tonal" size="small" type="button" :loading="isPending" :disabled="isPending" @click="onRetryClick">
                    {{ retryLabel }}
                </v-btn>
                <v-btn variant="text" size="small" :to="{ name: 'paper-detail', params: { id: paper.id } }">Open</v-btn>
            </div>
        </div>

        <div v-if="activeWithoutJob" class="mt-2">
            <v-progress-linear indeterminate height="2" color="primary" aria-label="Waiting for worker updates" />
            <div class="text-caption text-medium-emphasis mt-1">Waiting for worker updates...</div>
        </div>

        <div v-if="jobId" class="mt-3">
            <div v-if="jobQuery.isPending.value && !job" class="d-flex align-center ga-2 text-caption text-medium-emphasis" role="status">
                <v-progress-circular indeterminate size="14" color="primary" />
                <span>Loading job details...</span>
            </div>
            <template v-else-if="job">
                <v-progress-linear
                    v-if="isActiveJobState(job.state)"
                    indeterminate
                    height="2"
                    color="primary"
                    class="mb-2"
                    aria-label="Ingestion job in progress"
                />
                <div class="d-flex flex-wrap align-center ga-3 text-caption">
                    <v-chip :color="jobStateColor(job.state)" size="small" variant="tonal" data-row-job-state>{{ job.state }}</v-chip>
                    <span
                        >Stage: <strong>{{ job.stage }}</strong></span
                    >
                    <span
                        >Attempts: <strong>{{ job.attempt_count }} / {{ job.max_attempts }}</strong></span
                    >
                    <span v-if="job.state === 'retrying' && job.next_attempt_at">Next attempt: {{ formatTimestamp(job.next_attempt_at) }}</span>
                </div>
                <v-alert v-if="showJobLastError" :type="jobErrorType" variant="tonal" density="compact" class="mt-2" data-row-job-error>
                    {{ job.last_error }}
                </v-alert>
            </template>
            <v-alert v-else-if="jobQuery.isError.value" type="warning" variant="tonal" density="compact" class="mt-2" data-row-job-notice>
                Job status unavailable: {{ formatApiError(jobError) }}
            </v-alert>
        </div>

        <v-alert v-if="paper.ingest_error" type="error" variant="tonal" density="compact" class="mt-3" data-paper-ingest-error>
            {{ paper.ingest_error }}
        </v-alert>

        <v-alert v-if="rowError" type="error" variant="tonal" density="compact" class="mt-3" role="alert" data-row-reingest-error>
            {{ rowError }}
        </v-alert>

        <v-dialog v-model="showConfirm" max-width="480">
            <v-card title="Re-ingest paper?">
                <v-card-text>Re-ingest replaces extracted content; notes, categories, ratings and manual metadata are preserved.</v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn variant="text" type="button" @click="showConfirm = false">Cancel</v-btn>
                    <v-btn color="primary" variant="tonal" type="button" :loading="isPending" :disabled="isPending" @click="confirmReingest">Re-ingest</v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>

        <TargetedIngestDialog v-if="ingestOpen" v-model="ingestOpen" :paper="paper" />
    </v-card>
</template>
