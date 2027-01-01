<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import type { CategoryTreeNode } from "@/api/types";
import { canonicalTypes, createDefaultSearchState, type SearchState } from "../composables/useSearchUrlState";
import { draftToState, stateToDraft, type SearchDraft, type SearchDraftErrors } from "../form";
import SearchFiltersPanel from "./SearchFiltersPanel.vue";

const props = withDefaults(
    defineProps<{
        state: SearchState;
        categories: CategoryTreeNode[];
        categoriesLoading?: boolean;
        loading?: boolean;
    }>(),
    { categoriesLoading: false, loading: false }
);

const emit = defineEmits<{
    apply: [patch: Partial<SearchState>];
    clearFilters: [];
}>();

const draft = ref<SearchDraft>(stateToDraft(props.state));
const errors = reactive<SearchDraftErrors>({ q: "", types: "", year_from: "", year_to: "" });
const openFilters = ref([0]);

function clearErrors() {
    errors.q = "";
    errors.types = "";
    errors.year_from = "";
    errors.year_to = "";
}

watch(
    () => props.state,
    state => {
        draft.value = stateToDraft(state);
    },
    { deep: true }
);

function hasCommittedQuery(): boolean {
    return props.state.q.trim().length > 0;
}

function updateField<K extends keyof SearchDraft>(key: K, value: SearchDraft[K], discrete = false) {
    draft.value = { ...draft.value, [key]: value };
    if (key === "q") errors.q = "";
    if (key === "types") errors.types = "";
    if (key === "year_from") errors.year_from = "";
    if (key === "year_to") errors.year_to = "";
    if (discrete && hasCommittedQuery()) {
        emit("apply", { [key]: value } as Partial<SearchState>);
    }
}

function onModeChange(value: unknown) {
    const mode = (value ?? draft.value.mode) as SearchDraft["mode"];
    updateField("mode", mode, true);
}

function toggleType(type: SearchDraft["types"][number], checked: boolean) {
    const next = checked ? canonicalTypes([...draft.value.types, type]) : canonicalTypes(draft.value.types.filter(item => item !== type));
    updateField("types", next, next.length > 0);
    if (next.length === 0) {
        errors.types = "Select at least one result type.";
    }
}

function onFiltersUpdate(next: SearchDraft) {
    const previous = draft.value;
    draft.value = next;
    if (!hasCommittedQuery()) return;
    const discrete: Partial<SearchState> = {};
    if (next.category !== previous.category) discrete.category = next.category;
    if (next.section_kind !== previous.section_kind) discrete.section_kind = next.section_kind;
    if (next.debug !== previous.debug) discrete.debug = next.debug;
    if (Object.keys(discrete).length > 0) emit("apply", discrete);
}

function submitForm() {
    clearErrors();
    const result = draftToState(draft.value);
    if (!result.state) {
        Object.assign(errors, result.errors);
        return;
    }
    emit("apply", result.state);
}

function applyOnBlur() {
    if (!draft.value.q.trim()) return;
    const result = draftToState(draft.value);
    if (!result.state) return;
    const previous = props.state;
    const changed = Object.keys(result.state).some(key => {
        const field = key as keyof SearchState;
        return JSON.stringify(result.state?.[field]) !== JSON.stringify(previous[field]);
    });
    if (changed) emit("apply", result.state);
}

function clearFilters() {
    clearErrors();
    draft.value = stateToDraft(createDefaultSearchState(draft.value.q));
    emit("clearFilters");
}
</script>

<template>
    <v-card variant="outlined" class="mb-5">
        <v-card-text>
            <form @submit.prevent="submitForm">
                <div class="d-flex flex-wrap ga-3 align-start mb-4">
                    <v-text-field
                        :model-value="draft.q"
                        data-testid="search-query"
                        label="Search papers, web pages, notes and figures"
                        maxlength="1000"
                        :error-messages="errors.q"
                        autocomplete="off"
                        hide-details="auto"
                        class="flex-grow-1"
                        style="min-width: 240px"
                        @update:model-value="value => updateField('q', String(value ?? ''))"
                        @blur="applyOnBlur"
                    />
                    <v-btn type="submit" color="primary" :loading="loading" data-testid="search-submit">Search</v-btn>
                </div>

                <div class="d-flex flex-wrap align-center ga-4 mb-4">
                    <div>
                        <div class="text-caption text-medium-emphasis mb-1">Search mode</div>
                        <v-btn-toggle :model-value="draft.mode" mandatory density="comfortable" @update:model-value="onModeChange">
                            <v-btn value="hybrid">Hybrid</v-btn>
                            <v-btn value="keyword">Keyword</v-btn>
                            <v-btn value="semantic">Semantic</v-btn>
                        </v-btn-toggle>
                    </div>
                    <div>
                        <div class="text-caption text-medium-emphasis mb-1">Types</div>
                        <div class="d-flex flex-wrap ga-2 align-center">
                            <v-checkbox
                                v-for="typeOption in ['paper', 'web_page', 'note', 'figure']"
                                :key="typeOption"
                                :data-testid="`type-${typeOption}`"
                                :model-value="draft.types.includes(typeOption as SearchDraft['types'][number])"
                                :label="typeOption[0].toUpperCase() + typeOption.slice(1)"
                                hide-details
                                density="compact"
                                color="primary"
                                @update:model-value="value => toggleType(typeOption as SearchDraft['types'][number], Boolean(value))"
                            />
                        </div>
                        <div v-if="errors.types" class="text-caption text-error mt-1">{{ errors.types }}</div>
                    </div>
                </div>

                <p v-if="draft.mode === 'semantic'" class="text-caption text-medium-emphasis mb-3">
                    Semantic search uses configured embedding spaces and may return no results when none are configured. Use Keyword or Hybrid as a fallback.
                </p>

                <v-expansion-panels v-model="openFilters" variant="accordion" class="mb-3">
                    <v-expansion-panel title="Filters">
                        <v-expansion-panel-text>
                            <SearchFiltersPanel
                                :model-value="draft"
                                :categories="categories"
                                :categories-loading="categoriesLoading"
                                :errors="errors"
                                @update:model-value="onFiltersUpdate"
                                @blur="applyOnBlur"
                            />
                        </v-expansion-panel-text>
                    </v-expansion-panel>
                </v-expansion-panels>

                <div class="d-flex flex-wrap ga-2">
                    <v-btn type="submit" color="primary" :loading="loading" data-testid="search-submit-bottom">Search</v-btn>
                    <v-btn variant="text" data-testid="search-clear-filters" @click="clearFilters">Clear filters</v-btn>
                </div>
            </form>
        </v-card-text>
    </v-card>
</template>
