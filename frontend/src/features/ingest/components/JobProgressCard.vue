<script setup lang="ts">
import { computed } from "vue";
import { useJob } from "@/api/jobs";
import type { JobStage } from "@/api/types";
import { formatTimestamp, isActiveJobState, isIdentityMismatchMessage, isTerminalJobState, jobStateColor } from "../validation";
import { useIngestJobs } from "../useIngestJobs";

const props = defineProps<{
    paperId: string;
    jobId: string;
}>();

const STAGES: JobStage[] = ["resolve", "fetch", "parse", "structure", "embed", "finalize"];

const registry = useIngestJobs();
const tracked = computed(() => {
    const entry = registry.trackedJobForPaper(props.paperId);
    return entry && entry.jobId === props.jobId ? entry : null;
});

const polling = computed(() => {
    const entry = tracked.value;
    if (!entry || entry.missing) return false;
    return entry.state === null || isActiveJobState(entry.state);
});

const { data: job, isPending, isError, error } = useJob(() => props.jobId, { poll: polling });

const currentStage = computed(() => job.value?.stage ?? null);
const state = computed(() => job.value?.state ?? null);
const isTerminal = computed(() => Boolean(state.value && isTerminalJobState(state.value)));
const canDismiss = computed(() => isTerminal.value || Boolean(tracked.value?.missing) || isError.value);
const lastErrorType = computed(() => (state.value === "retrying" ? "warning" : "error"));
const identityMismatch = computed(() => isIdentityMismatchMessage(job.value?.last_error));
const lastErrorTitle = computed(() => (identityMismatch.value ? "Identity mismatch" : "Last error"));

function dismiss() {
    registry.dismiss(props.paperId);
}
</script>

<template>
    <v-card variant="outlined" class="mb-4" :data-job-card="jobId">
        <v-card-title class="d-flex align-center flex-wrap ga-2">
            <span class="text-subtitle-1">Ingestion job</span>
            <v-chip v-if="state" :color="jobStateColor(state)" size="small" variant="tonal" data-job-state>{{ state }}</v-chip>
            <v-spacer />
            <v-btn v-if="canDismiss" variant="text" size="small" type="button" @click="dismiss">Dismiss</v-btn>
        </v-card-title>
        <v-card-text>
            <div class="text-caption text-medium-emphasis mb-3">
                Paper <router-link :to="{ name: 'paper-detail', params: { id: paperId } }">{{ paperId }}</router-link> · Job <code>{{ jobId }}</code>
            </div>

            <div v-if="isPending && !job" class="d-flex align-center ga-2 text-medium-emphasis" role="status">
                <v-progress-circular indeterminate size="18" color="primary" />
                <span class="text-body-2">Loading job status...</span>
            </div>

            <v-alert v-if="isError && !job" type="warning" variant="tonal" density="compact" class="mb-3" data-job-notice>
                {{ error?.message || "Job status is unavailable." }}
            </v-alert>

            <template v-if="job">
                <div class="stage-stepper d-flex flex-wrap ga-2 mb-3" aria-label="Job stages">
                    <v-chip
                        v-for="stage in STAGES"
                        :key="stage"
                        size="small"
                        class="stage-chip"
                        :color="stage === currentStage ? 'primary' : undefined"
                        :variant="stage === currentStage ? 'flat' : job.stage && STAGES.indexOf(stage) < STAGES.indexOf(job.stage) ? 'tonal' : 'text'"
                        :aria-current="stage === currentStage ? 'step' : undefined"
                        :data-current-stage="stage === currentStage ? 'true' : 'false'"
                    >
                        {{ stage }}
                    </v-chip>
                </div>

                <div class="d-flex flex-wrap ga-4 text-body-2 mb-2">
                    <span
                        >Stage: <strong>{{ job.stage }}</strong></span
                    >
                    <span
                        >Attempts: <strong data-job-attempts>{{ job.attempt_count }} / {{ job.max_attempts }}</strong></span
                    >
                    <span v-if="job.started_at">Started: {{ formatTimestamp(job.started_at) }}</span>
                    <span v-if="job.finished_at">Finished: {{ formatTimestamp(job.finished_at) }}</span>
                </div>

                <div v-if="job.state === 'retrying' && job.next_attempt_at" class="text-body-2 text-medium-emphasis mb-2" data-next-attempt>
                    Next attempt at: {{ formatTimestamp(job.next_attempt_at) }}
                </div>

                <v-alert v-if="job.last_error" :type="lastErrorType" variant="tonal" density="compact" class="mt-2" :title="lastErrorTitle" data-job-error>
                    {{ job.last_error }}
                    <div v-if="identityMismatch" class="text-body-2 mt-1">The paper was left unchanged.</div>
                </v-alert>
            </template>

            <div class="mt-4 d-flex flex-wrap ga-2">
                <v-btn variant="text" :to="{ name: 'paper-detail', params: { id: paperId } }">Open paper</v-btn>
            </div>
        </v-card-text>
    </v-card>
</template>

<style scoped>
.stage-chip {
    cursor: default;
}
</style>
