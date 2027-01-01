<script setup lang="ts">
import { formatApiError } from "@/api/client";
import ErrorState from "@/components/ErrorState.vue";
import EmptyState from "@/components/EmptyState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { RelatedPaper } from "@/api/types";
import PaginationControls from "@/features/content/components/PaginationControls.vue";

withDefaults(
    defineProps<{
        items: RelatedPaper[];
        total: number;
        limit: number;
        offset: number;
        loading?: boolean;
        fetching?: boolean;
        error?: unknown | null;
    }>(),
    { loading: false, fetching: false }
);

const emit = defineEmits<{ retry: []; page: [offset: number] }>();
</script>

<template>
    <div data-testid="related-papers">
        <h2 class="text-subtitle-1 mb-3">Related papers</h2>
        <LoadingState v-if="loading && items.length === 0" label="Loading related papers..." />
        <ErrorState v-else-if="error && items.length === 0" :error="error" retryable @retry="emit('retry')" />
        <template v-else>
            <v-alert v-if="error" type="error" variant="tonal" class="mb-3">
                <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                    <span>{{ formatApiError(error) }}</span>
                    <v-btn variant="text" color="error" @click="emit('retry')">Retry</v-btn>
                </div>
            </v-alert>
            <v-progress-linear v-if="fetching && items.length > 0" indeterminate color="primary" class="mb-3" />
            <EmptyState v-if="items.length === 0" title="No related papers yet" icon="mdi-graph-outline" />
            <template v-else>
                <v-card v-for="item in items" :key="item.id" variant="outlined" class="mb-3" data-testid="related-item">
                    <v-card-text class="py-3">
                        <router-link :to="{ name: 'paper-detail', params: { id: item.id } }" class="text-subtitle-2 font-weight-medium text-decoration-none">
                            {{ item.title || "Untitled paper" }}
                        </router-link>
                        <div class="text-body-2 text-medium-emphasis mt-1">
                            <span v-if="item.year !== null">{{ item.year }}</span>
                            <span v-if="item.year !== null && item.venue"> · </span>
                            <span v-if="item.venue">{{ item.venue }}</span>
                        </div>
                        <ul class="mt-2 mb-0 pl-4">
                            <li v-for="(reason, index) in item.reasons" :key="index" class="text-body-2 mb-1">
                                <v-chip size="x-small" variant="outlined" class="mr-2">{{ reason.type }}</v-chip>
                                <span>{{ reason.description }}</span>
                                <span v-if="reason.detail" class="text-medium-emphasis"> — {{ reason.detail }}</span>
                            </li>
                        </ul>
                    </v-card-text>
                </v-card>
                <PaginationControls :total="total" :limit="limit" :offset="offset" :disabled="fetching" @change="offset => emit('page', offset)" />
            </template>
        </template>
    </div>
</template>
