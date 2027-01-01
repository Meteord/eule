<script setup lang="ts">
import { formatApiError } from "@/api/client";
import type { SearchHit } from "@/api/types";
import SearchResultCard from "./SearchResultCard.vue";

withDefaults(
    defineProps<{
        hits: SearchHit[];
        total: number;
        debug?: boolean;
        loading?: boolean;
        fetching?: boolean;
        loadingMore?: boolean;
        hasMore?: boolean;
        capped?: boolean;
        error?: unknown | null;
    }>(),
    {
        debug: false,
        loading: false,
        fetching: false,
        loadingMore: false,
        hasMore: false,
        capped: false
    }
);

const emit = defineEmits<{ retry: []; loadMore: [] }>();
</script>

<template>
    <div v-if="loading" class="d-flex flex-column ga-3" role="status" aria-label="Loading search results" data-testid="search-loading">
        <v-skeleton-loader v-for="index in 3" :key="index" type="article" />
    </div>
    <div v-else>
        <v-progress-linear v-if="fetching && hits.length > 0" indeterminate color="primary" class="mb-3" />

        <v-alert v-if="error && hits.length > 0" type="error" variant="tonal" class="mb-3">
            <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                <span>{{ formatApiError(error) }}</span>
                <v-btn variant="text" color="error" @click="emit('retry')">Retry</v-btn>
            </div>
        </v-alert>

        <div v-if="hits.length > 0" class="mb-3 text-body-2 text-medium-emphasis" data-testid="search-summary">
            Showing {{ hits.length }} of {{ total }} match(es)
        </div>

        <SearchResultCard v-for="hit in hits" :key="`${hit.type}-${hit.id}`" :hit="hit" :debug="debug" />

        <div v-if="hasMore" class="d-flex justify-center mt-4">
            <v-btn variant="outlined" color="primary" :loading="loadingMore" @click="emit('loadMore')">Load more</v-btn>
        </div>
        <p v-else-if="capped" class="text-body-2 text-medium-emphasis text-center mt-4">Showing the first 500 matches — refine your search to see more.</p>
    </div>
</template>
