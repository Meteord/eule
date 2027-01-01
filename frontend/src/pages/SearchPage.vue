<script setup lang="ts">
import { computed } from "vue";
import { getValidationErrors, isApiError } from "@/api/client";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import SearchForm from "@/features/search/components/SearchForm.vue";
import SearchResultList from "@/features/search/components/SearchResultList.vue";
import { useSearchUrlState, createDefaultSearchState, type SearchState } from "@/features/search/composables/useSearchUrlState";
import { MAX_SEARCH_DEPTH, SEARCH_PAGE_SIZE, useSearchInfiniteQuery } from "@/features/search/hooks";
import { useCategoriesQuery } from "@/features/categories/hooks";
import type { SearchHit } from "@/api/types";

const { state, params, invalidYearRange, apply } = useSearchUrlState();
const searchQuery = useSearchInfiniteQuery(params);
const categoriesQuery = useCategoriesQuery();

const categories = computed(() => categoriesQuery.data.value?.items ?? []);
const pages = computed(() => searchQuery.data.value?.pages ?? []);

const hits = computed<SearchHit[]>(() => {
    const seen = new Set<string>();
    const combined: SearchHit[] = [];
    for (const page of pages.value) {
        for (const hit of page.hits) {
            const key = `${hit.type}:${hit.id}`;
            if (seen.has(key)) continue;
            seen.add(key);
            combined.push(hit);
        }
    }
    return combined;
});

const total = computed(() => {
    const last = pages.value[pages.value.length - 1];
    return last?.total ?? 0;
});

const rawFetched = computed(() => pages.value.reduce((sum, page) => sum + page.hits.length, 0));
const lastPageFull = computed(() => {
    const last = pages.value[pages.value.length - 1];
    return Boolean(last && last.hits.length >= SEARCH_PAGE_SIZE);
});
const capped = computed(() => rawFetched.value >= MAX_SEARCH_DEPTH && lastPageFull.value);

const hasActiveFilters = computed(() => {
    const current = state.value;
    return Boolean(current.category || current.year_from !== null || current.year_to !== null || current.author || current.paper_id || current.section_kind);
});

const loading = computed(() => params.value !== null && searchQuery.isLoading.value);
const initialError = computed(() => searchQuery.isError.value && hits.value.length === 0);
const queryError = computed(() => searchQuery.error.value);
const validationIssues = computed(() => getValidationErrors(queryError.value));
const isEmbeddingError = computed(() => isApiError(queryError.value) && queryError.value.code === "embedding_error");

function clearFilters() {
    const defaults = createDefaultSearchState(state.value.q);
    apply({
        mode: defaults.mode,
        types: defaults.types,
        category: null,
        year_from: null,
        year_to: null,
        author: "",
        paper_id: "",
        section_kind: null,
        debug: false
    });
}

function switchToKeyword() {
    apply({ mode: "keyword" });
}

function loadMore() {
    if (searchQuery.hasNextPage.value && !searchQuery.isFetchingNextPage.value) {
        void searchQuery.fetchNextPage();
    }
}

function retry() {
    void searchQuery.refetch();
}

function applyPatch(patch: Partial<SearchState>) {
    void apply(patch);
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-4">Search</h1>

        <SearchForm
            :state="state"
            :categories="categories"
            :categories-loading="categoriesQuery.isPending.value"
            :loading="searchQuery.isFetching.value"
            @apply="applyPatch"
            @clear-filters="clearFilters"
        />

        <v-alert v-if="invalidYearRange" type="warning" variant="tonal" class="mb-4">
            Year from must be less than or equal to year to. Fix the year range to run the search.
        </v-alert>

        <EmptyState
            v-else-if="!params"
            title="Search papers, notes and figures"
            description="Enter a query above to search your research knowledge base."
            icon="mdi-magnify"
        />

        <SearchResultList v-else-if="loading" :hits="[]" :total="0" loading />

        <div v-else-if="initialError" class="mb-4">
            <ErrorState :error="queryError" :title="isEmbeddingError ? 'Search embedding failed' : 'Search failed'" retryable @retry="retry" />
            <v-alert v-if="validationIssues.length > 0" type="warning" variant="tonal" class="mt-2">
                <ul class="pl-4">
                    <li v-for="(issue, index) in validationIssues" :key="index">{{ issue.msg }}</li>
                </ul>
            </v-alert>
            <v-btn v-if="isEmbeddingError" variant="tonal" color="primary" class="mt-2" @click="switchToKeyword">Switch to keyword search</v-btn>
        </div>

        <div v-else-if="pages.length > 0 && hits.length === 0">
            <EmptyState
                v-if="state.mode === 'semantic'"
                title="No semantic matches found"
                description="Semantic search requires configured embedding spaces; if EULE_EMBEDDING_SPACES is empty, use Keyword search (or Hybrid, which still searches keywords)."
                icon="mdi-vector-search"
            >
                <v-btn color="primary" @click="switchToKeyword">Search in keyword mode</v-btn>
            </EmptyState>
            <EmptyState
                v-else-if="hasActiveFilters"
                title="No results with the current filters"
                description="Try a different query or clear the active filters."
                icon="mdi-filter-off-outline"
            >
                <v-btn color="primary" variant="tonal" @click="clearFilters">Clear filters</v-btn>
            </EmptyState>
            <EmptyState
                v-else
                :title="`No results for “${state.q}”`"
                description="Try a broader query, another search mode, or a different result type."
                icon="mdi-file-search-outline"
            />
        </div>

        <SearchResultList
            v-else-if="pages.length > 0"
            :hits="hits"
            :total="total"
            :debug="state.debug"
            :fetching="searchQuery.isFetching.value"
            :loading-more="searchQuery.isFetchingNextPage.value"
            :has-more="searchQuery.hasNextPage.value"
            :capped="capped"
            :error="searchQuery.isError.value ? queryError : null"
            @retry="retry"
            @load-more="loadMore"
        />
    </section>
</template>
