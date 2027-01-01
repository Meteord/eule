<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { useQuery, useQueryClient } from "@tanstack/vue-query";
import { formatApiError } from "@/api/client";
import { getWebPage, isActiveWebPageStatus, refreshWebPage } from "@/api/webPages";

const route = useRoute();
const pageId = computed(() => String(route.params.id ?? ""));
const queryClient = useQueryClient();
const actionError = ref<string | null>(null);
const refreshing = ref(false);

const pageQuery = useQuery({
    queryKey: computed(() => ["web-pages", pageId.value]),
    queryFn: ({ signal }) => getWebPage(pageId.value, signal),
    enabled: computed(() => pageId.value.length > 0),
    retry: false,
    refetchInterval: query => (query.state.data && isActiveWebPageStatus(query.state.data.status) ? 2000 : false),
    refetchIntervalInBackground: false
});
const page = computed(() => pageQuery.data.value);

async function refresh() {
    if (!page.value || refreshing.value) return;
    refreshing.value = true;
    actionError.value = null;
    try {
        await refreshWebPage(page.value.id);
        await queryClient.invalidateQueries({ queryKey: ["web-pages", page.value.id] });
    } catch (error) {
        actionError.value = formatApiError(error);
    } finally {
        refreshing.value = false;
    }
}
</script>

<template>
    <section>
        <div class="d-flex align-center ga-3 mb-4">
            <v-btn to="/ingest" variant="text" prepend-icon="mdi-arrow-left">Add content</v-btn>
            <v-spacer />
            <v-btn v-if="page" variant="tonal" :loading="refreshing" :disabled="isActiveWebPageStatus(page.status)" @click="refresh">Refresh</v-btn>
        </div>
        <v-alert v-if="pageQuery.isPending.value" type="info" variant="tonal">Loading page…</v-alert>
        <v-alert v-else-if="pageQuery.isError.value" type="error" variant="tonal">{{ formatApiError(pageQuery.error.value) }}</v-alert>
        <v-alert v-else-if="!page" type="warning" variant="tonal">Web page not found.</v-alert>
        <template v-else>
            <h1 class="text-h4 mb-1">{{ page.title || page.url }}</h1>
            <p v-if="page.site_name || page.author" class="text-medium-emphasis mb-2">
                <span v-if="page.site_name">{{ page.site_name }}</span>
                <span v-if="page.site_name && page.author"> · </span>
                <span v-if="page.author">{{ page.author }}</span>
            </p>
            <a :href="page.final_url || page.url" target="_blank" rel="noopener noreferrer" class="d-inline-block mb-3">{{ page.url }}</a>
            <v-alert v-if="actionError" type="error" variant="tonal" class="mb-4">{{ actionError }}</v-alert>
            <v-alert v-if="page.status === 'failed' || page.ingest_error" type="warning" variant="tonal" class="mb-4">
                {{ page.ingest_error || "Page extraction failed." }}
                <template v-if="page.has_content">The previously fetched content is still shown below.</template>
            </v-alert>
            <v-alert v-else-if="isActiveWebPageStatus(page.status)" type="info" variant="tonal" class="mb-4">Fetching and extracting this page…</v-alert>
            <v-alert v-else-if="!page.has_content" type="info" variant="tonal" class="mb-4"
                >This web page is a citation stub and has not been fetched yet.</v-alert
            >
            <article v-if="page.sections.length" class="web-page-content">
                <section v-for="section in page.sections" :key="section.id" :class="section.level && section.level <= 2 ? 'mt-5' : 'mt-3'">
                    <h2 v-if="section.level && section.level <= 2" class="text-h5 mb-2">{{ section.title }}</h2>
                    <h3 v-else class="text-h6 mb-2">{{ section.title }}</h3>
                    <p class="web-page-section-text">{{ section.text }}</p>
                </section>
            </article>
        </template>
    </section>
</template>

<style scoped>
.web-page-content {
    max-width: 80ch;
}
.web-page-section-text {
    white-space: pre-wrap;
    line-height: 1.65;
}
</style>
