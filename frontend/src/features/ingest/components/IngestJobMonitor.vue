<script setup lang="ts">
import JobProgressCard from "./JobProgressCard.vue";
import { useIngestJobs } from "../useIngestJobs";

const { trackedJobs } = useIngestJobs();
</script>

<template>
    <section v-if="trackedJobs.length > 0" class="mb-6" aria-label="Ingestion jobs">
        <h2 class="text-h6 mb-3">Ingestion jobs</h2>
        <JobProgressCard v-for="tracked in trackedJobs" :key="tracked.jobId" :paper-id="tracked.paperId" :job-id="tracked.jobId" />
    </section>
</template>
