<script setup lang="ts">
import { computed, watch } from "vue";
import { usePapers } from "@/api/hooks/papers";
import type { PaperStatus } from "@/api/types";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import PaperStatusRow from "./PaperStatusRow.vue";
import { PAGE_SIZE_OPTIONS, PAPER_STATUS_OPTIONS, usePaperListControls } from "../usePaperListControls";

const { page, limit, statusFilter, yearInput, yearError, hasActiveFilters, offset, params, clearFilters } = usePaperListControls();

const { data, isPending, isError, error, refetch, isFetching } = usePapers(() => params.value);

const total = computed(() => data.value?.total ?? 0);
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / limit.value)));
const rangeStart = computed(() => (total.value === 0 ? 0 : offset.value + 1));
const rangeEnd = computed(() => Math.min(offset.value + limit.value, total.value));
const showEmpty = computed(() => !isPending.value && !isError.value && data.value !== undefined && data.value.items.length === 0);

watch(total, value => {
    if (value <= 0) return;
    const maxPage = Math.max(1, Math.ceil(value / limit.value));
    if (page.value > maxPage) page.value = maxPage;
});

function focusIngestForm() {
    const form = document.getElementById("ingest-form");
    if (!form) return;
    if (typeof form.scrollIntoView === "function") form.scrollIntoView({ behavior: "smooth", block: "start" });
    const focusable = form.querySelector<HTMLElement>("input:not([type='file']), button, [role='button']");
    focusable?.focus();
}

function applyStatusFilter(status: PaperStatus | "all") {
    statusFilter.value = status;
    page.value = 1;
}

defineExpose({ applyStatusFilter });
</script>

<template>
    <section aria-label="Paper library">
        <div class="d-flex flex-wrap align-center ga-3 mb-3">
            <h2 class="text-h6">Your library</h2>
            <v-spacer />
            <span v-if="data" class="text-caption text-medium-emphasis" data-range-summary>Showing {{ rangeStart }}–{{ rangeEnd }} of {{ total }}</span>
        </div>

        <v-card variant="outlined" class="mb-4">
            <v-card-text>
                <div class="controls-grid">
                    <v-select
                        v-model="statusFilter"
                        :items="PAPER_STATUS_OPTIONS"
                        item-title="title"
                        item-value="value"
                        label="Status"
                        hide-details
                        data-status-filter
                    />
                    <v-text-field
                        v-model="yearInput"
                        label="Year"
                        type="number"
                        min="1"
                        max="9999"
                        placeholder="Any year"
                        :error-messages="yearError ?? undefined"
                        hide-details="auto"
                        data-year-filter
                    />
                    <v-select v-model="limit" :items="PAGE_SIZE_OPTIONS" label="Per page" hide-details data-limit-select />
                    <v-btn v-if="hasActiveFilters" variant="text" type="button" @click="clearFilters">Clear filters</v-btn>
                </div>
            </v-card-text>
        </v-card>

        <v-progress-linear v-if="isFetching && !isPending" indeterminate color="primary" class="mb-3" aria-label="Refreshing papers" />

        <LoadingState v-if="isPending" label="Loading papers..." />
        <ErrorState v-else-if="isError" :error="error" title="Could not load papers" retryable @retry="refetch()" />
        <EmptyState v-else-if="showEmpty && hasActiveFilters" title="No papers match these filters" description="Try a different status or year.">
            <v-btn color="primary" variant="tonal" type="button" @click="clearFilters">Clear filters</v-btn>
        </EmptyState>
        <EmptyState v-else-if="showEmpty" title="No papers yet" description="Upload a PDF, paste a URL or enter an identifier to add your first paper.">
            <v-btn color="primary" type="button" @click="focusIngestForm">Add a paper</v-btn>
        </EmptyState>
        <template v-else-if="data">
            <div>
                <PaperStatusRow v-for="paper in data.items" :key="paper.id" :paper="paper" />
            </div>
            <div v-if="total > 0" class="d-flex flex-wrap align-center justify-space-between ga-3 mt-4">
                <span class="text-caption text-medium-emphasis"> Page {{ page }} of {{ pageCount }} · {{ total }} paper{{ total === 1 ? "" : "s" }} </span>
                <v-pagination v-if="pageCount > 1" v-model="page" :length="pageCount" :total-visible="5" />
            </div>
        </template>
    </section>
</template>

<style scoped>
.controls-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px;
    align-items: center;
}
</style>
