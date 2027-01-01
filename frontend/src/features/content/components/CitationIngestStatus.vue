<script setup lang="ts">
import { computed } from "vue";
import { formatApiError } from "@/api/client";
import { useJob } from "@/api/jobs";
import type { JobState } from "@/api/types";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { isActiveJobState, isIdentityMismatchMessage, jobStateColor } from "@/features/ingest/validation";

const props = defineProps<{ paperId: string }>();

const registry = useIngestJobs();
const tracked = computed(() => {
    const entry = registry.trackedJobForPaper(props.paperId);
    return entry && !entry.dismissed ? entry : null;
});
const jobId = computed(() => tracked.value?.jobId ?? "");
const polling = computed(() => {
    const entry = tracked.value;
    if (!entry || entry.missing) return false;
    return entry.state === null || isActiveJobState(entry.state);
});
const { data: job, isError, error } = useJob(jobId, { poll: polling });

const jobState = computed<JobState | null>(() => job.value?.state ?? tracked.value?.state ?? null);
const isActive = computed(() => {
    const entry = tracked.value;
    if (!entry || entry.missing) return false;
    if (jobState.value) return isActiveJobState(jobState.value);
    return entry.state === null || isActiveJobState(entry.state);
});
const progressLabel = computed(() => {
    if (jobState.value) return jobState.value;
    if (tracked.value?.paperStatus) return tracked.value.paperStatus;
    return "queued";
});
const identityMismatch = computed(() => isIdentityMismatchMessage(job.value?.last_error));
const errorType = computed(() => (jobState.value === "retrying" ? "warning" : "error"));
const errorTitle = computed(() => (identityMismatch.value ? "Identity mismatch" : "Ingestion failed"));
</script>

<template>
    <div v-if="tracked" class="mt-2" data-testid="citation-ingest-status" :data-paper-id="paperId">
        <div v-if="isActive" class="d-flex align-center flex-wrap ga-2 text-caption text-medium-emphasis" role="status">
            <v-progress-circular indeterminate size="14" color="primary" />
            <span data-testid="citation-ingest-progress-label">Ingesting: {{ progressLabel }}</span>
            <span
                >Job <code>{{ tracked.jobId }}</code></span
            >
        </div>
        <template v-else>
            <div class="d-flex align-center flex-wrap ga-2 text-caption">
                <v-chip v-if="jobState" size="x-small" :color="jobStateColor(jobState)" variant="tonal" data-testid="citation-ingest-state">
                    {{ jobState }}
                </v-chip>
                <span v-if="tracked.missing" class="text-medium-emphasis">Job status unavailable.</span>
            </div>
            <v-alert
                v-if="job?.last_error"
                :type="errorType"
                variant="tonal"
                density="compact"
                class="mt-2"
                :title="errorTitle"
                data-testid="citation-ingest-error"
            >
                {{ job.last_error }}
                <div v-if="identityMismatch" class="text-body-2 mt-1">The paper was left unchanged.</div>
            </v-alert>
            <v-alert v-else-if="isError && !job" type="warning" variant="tonal" density="compact" class="mt-2" data-testid="citation-ingest-job-notice">
                Job status unavailable: {{ formatApiError(error) }}
            </v-alert>
        </template>
    </div>
</template>
