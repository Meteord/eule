<script setup lang="ts">
import { computed } from "vue";
import { formatApiError } from "@/api/client";
import ErrorState from "@/components/ErrorState.vue";
import EmptyState from "@/components/EmptyState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CitationItem } from "@/api/types";
import { useIngestJobs } from "@/features/ingest/useIngestJobs";
import { isTargetEligibleStatus } from "@/features/ingest/validation";
import CitationIngestStatus from "./CitationIngestStatus.vue";
import PaginationControls from "./PaginationControls.vue";

const props = withDefaults(
    defineProps<{
        title: string;
        items: CitationItem[];
        total: number;
        limit: number;
        offset: number;
        loading?: boolean;
        fetching?: boolean;
        error?: unknown | null;
        emptyTitle?: string;
    }>(),
    {
        loading: false,
        fetching: false,
        emptyTitle: "No results"
    }
);

const emit = defineEmits<{ retry: []; page: [offset: number]; ingest: [item: CitationItem] }>();

const registry = useIngestJobs();
const activeTrackedPaperIds = computed(() => new Set(registry.activeJobs.value.map(entry => entry.paperId)));

const initialLoading = computed(() => props.loading && props.items.length === 0);
const initialError = computed(() => Boolean(props.error) && props.items.length === 0);

function actionLabel(item: CitationItem): string | null {
    if (!isTargetEligibleStatus(item.status)) return null;
    if (activeTrackedPaperIds.value.has(item.paper_id)) return null;
    return item.status === "failed" ? "Change source" : "Ingest";
}
</script>

<template>
    <div data-testid="citation-list">
        <h2 class="text-subtitle-1 mb-3">{{ title }}</h2>
        <LoadingState v-if="initialLoading" :label="`Loading ${title.toLowerCase()}...`" />
        <ErrorState v-else-if="initialError" :error="error" retryable @retry="emit('retry')" />
        <template v-else>
            <v-alert v-if="error" type="error" variant="tonal" class="mb-3">
                <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                    <span>{{ formatApiError(error) }}</span>
                    <v-btn variant="text" color="error" @click="emit('retry')">Retry</v-btn>
                </div>
            </v-alert>
            <v-progress-linear v-if="fetching && items.length > 0" indeterminate color="primary" class="mb-3" />
            <EmptyState v-if="items.length === 0" :title="emptyTitle" icon="mdi-link-variant" />
            <template v-else>
                <v-card
                    v-for="item in items"
                    :key="`${item.paper_id}-${item.source}`"
                    variant="outlined"
                    class="mb-2"
                    data-testid="citation-item"
                    :data-citation-paper-id="item.paper_id"
                >
                    <v-card-text class="py-3">
                        <div class="d-flex align-start justify-space-between flex-wrap ga-2">
                            <router-link
                                :to="{ name: 'paper-detail', params: { id: item.paper_id } }"
                                class="text-subtitle-2 font-weight-medium text-decoration-none"
                            >
                                {{ item.title || "Untitled paper" }}
                            </router-link>
                            <div class="d-flex align-center flex-wrap ga-2">
                                <v-chip
                                    size="x-small"
                                    :color="item.source === 'manual' ? 'primary' : 'default'"
                                    :variant="item.source === 'manual' ? 'flat' : 'outlined'"
                                    data-testid="citation-source"
                                >
                                    {{ item.source }}
                                </v-chip>
                                <v-chip size="x-small" variant="outlined" data-testid="citation-status">{{ item.status }}</v-chip>
                                <v-btn
                                    v-if="actionLabel(item)"
                                    size="small"
                                    variant="tonal"
                                    color="primary"
                                    prepend-icon="mdi-tray-arrow-down"
                                    data-testid="citation-ingest-action"
                                    @click="emit('ingest', item)"
                                >
                                    {{ actionLabel(item) }}
                                </v-btn>
                            </div>
                        </div>
                        <div class="text-body-2 text-medium-emphasis mt-1">
                            <span v-if="item.year !== null">{{ item.year }}</span>
                            <span v-if="item.year !== null && item.venue"> · </span>
                            <span v-if="item.venue">{{ item.venue }}</span>
                        </div>
                        <p v-if="item.context" class="text-body-2 mt-2 mb-0 font-italic">{{ item.context }}</p>
                        <CitationIngestStatus :paper-id="item.paper_id" />
                    </v-card-text>
                </v-card>
                <PaginationControls :total="total" :limit="limit" :offset="offset" :disabled="fetching" @change="offset => emit('page', offset)" />
            </template>
        </template>
    </div>
</template>
