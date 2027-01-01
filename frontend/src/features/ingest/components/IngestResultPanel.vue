<script setup lang="ts">
import { computed } from "vue";
import { usePaper } from "@/api/hooks/papers";
import type { PaperIngestResponse } from "@/api/types";
import PaperStatusChip from "@/components/PaperStatusChip.vue";

const props = defineProps<{ result: PaperIngestResponse }>();
const emit = defineEmits<{ "add-another": [] }>();

const paperQuery = usePaper(() => props.result.paper_id);
const paper = computed(() => paperQuery.data.value);
const currentStatus = computed(() => paper.value?.status ?? props.result.status);
const currentHasPdf = computed(() => (paper.value ? paper.value.has_pdf : null));
const reused = computed(() => props.result.status !== "queued");
const title = computed(() => paper.value?.title?.trim() || null);
</script>

<template>
    <v-card variant="outlined" class="mb-6" data-ingest-result>
        <v-card-title class="d-flex align-center flex-wrap ga-2">
            <v-icon icon="mdi-check-circle" color="success" />
            <span>Paper accepted</span>
            <PaperStatusChip :status="currentStatus" :has-pdf="currentHasPdf" />
        </v-card-title>
        <v-card-text>
            <div v-if="title" class="text-subtitle-1 font-weight-medium mb-1">{{ title }}</div>
            <div class="text-body-2">
                Paper ID: <code>{{ result.paper_id }}</code>
            </div>
            <div class="text-caption text-medium-emphasis">
                Job ID: <code>{{ result.job_id }}</code>
            </div>
            <v-alert v-if="reused" type="info" variant="tonal" density="compact" class="mt-3">
                An active ingestion job for this paper was reused; progress continues below.
            </v-alert>
            <div class="d-flex align-center flex-wrap ga-2 mt-4">
                <v-btn color="primary" :to="{ name: 'paper-detail', params: { id: result.paper_id } }">Open paper</v-btn>
                <v-btn variant="text" type="button" @click="emit('add-another')">Add another</v-btn>
            </div>
        </v-card-text>
    </v-card>
</template>
