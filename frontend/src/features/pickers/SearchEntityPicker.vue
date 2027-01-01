<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { formatApiError } from "@/api/client";
import type { SearchNoteHit, SearchPaperHit } from "@/api/types";
import { useSearch } from "@/api/hooks/search";

const props = withDefaults(
    defineProps<{
        type: "paper" | "note";
        label?: string;
        excludeIds?: string[];
        placeholder?: string;
    }>(),
    {
        label: undefined,
        excludeIds: () => [],
        placeholder: "Type to search..."
    }
);

const emit = defineEmits<{ select: [hit: SearchPaperHit | SearchNoteHit] }>();

const input = ref("");
const committed = ref("");
let timer: ReturnType<typeof setTimeout> | undefined;

watch(input, value => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
        committed.value = value.trim();
    }, 250);
});

onBeforeUnmount(() => {
    if (timer) clearTimeout(timer);
});

const params = computed(() => ({
    q: committed.value,
    mode: "keyword" as const,
    types: [props.type],
    top_k: 10
}));

const searchQuery = useSearch(params, {
    enabled: computed(() => committed.value.length > 0)
});

const hits = computed<(SearchPaperHit | SearchNoteHit)[]>(() => {
    const excluded = new Set(props.excludeIds);
    return (searchQuery.data.value?.hits ?? []).filter(
        (hit): hit is SearchPaperHit | SearchNoteHit => (props.type === "paper" ? hit.type === "paper" : hit.type === "note") && !excluded.has(hit.id)
    );
});

function optionTitle(hit: SearchPaperHit | SearchNoteHit): string {
    if (hit.type === "paper") return hit.payload.paper.title || "Untitled paper";
    return hit.payload.title || "Untitled note";
}

function optionSubtitle(hit: SearchPaperHit | SearchNoteHit): string {
    if (hit.type === "paper") {
        const paper = hit.payload.paper;
        return [paper.year, paper.venue].filter(Boolean).join(" · ");
    }
    const parts = [hit.payload.kind || "note"];
    if (hit.payload.paper) parts.push(hit.payload.paper.title || "Untitled paper");
    return parts.join(" · ");
}

function select(hit: SearchPaperHit | SearchNoteHit) {
    emit("select", hit);
    input.value = "";
    committed.value = "";
}
</script>

<template>
    <div data-testid="search-entity-picker">
        <v-text-field
            v-model="input"
            :label="label ?? `Search ${type === 'paper' ? 'papers' : 'notes'}`"
            :placeholder="placeholder"
            prepend-inner-icon="mdi-magnify"
            hide-details
            autocomplete="off"
            data-testid="entity-picker-input"
        />
        <div class="mt-2">
            <div v-if="searchQuery.isFetching.value" class="text-caption text-medium-emphasis">Searching...</div>
            <v-alert v-else-if="searchQuery.isError.value" type="error" variant="tonal" density="compact" class="mt-1">
                <div class="d-flex align-center justify-space-between ga-2">
                    <span>{{ formatApiError(searchQuery.error.value) }}</span>
                    <v-btn variant="text" size="small" color="error" @click="searchQuery.refetch()">Retry</v-btn>
                </div>
            </v-alert>
            <template v-else-if="committed.length > 0 && searchQuery.isSuccess.value">
                <div v-if="hits.length === 0" class="text-caption text-medium-emphasis py-1">No matches found.</div>
                <v-list v-else density="compact" class="border rounded" data-testid="entity-picker-results">
                    <v-list-item v-for="hit in hits" :key="`${hit.type}-${hit.id}`" :data-testid="`picker-option-${hit.id}`" @click="select(hit)">
                        <template #title>{{ optionTitle(hit) }}</template>
                        <template #subtitle>{{ optionSubtitle(hit) }}</template>
                    </v-list-item>
                </v-list>
            </template>
            <div v-else-if="input.trim().length > 0" class="text-caption text-medium-emphasis py-1">Type to search…</div>
        </div>
    </div>
</template>
