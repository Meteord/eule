<script setup lang="ts">
import { computed } from "vue";
import type { CategoryTreeNode, SectionKind } from "@/api/types";
import { flattenCategoryTree } from "@/features/categories/hooks";
import type { SearchDraft, SearchDraftErrors } from "../form";
import { SECTION_KINDS } from "../composables/useSearchUrlState";

const props = withDefaults(
    defineProps<{
        modelValue: SearchDraft;
        categories: CategoryTreeNode[];
        categoriesLoading?: boolean;
        errors?: Partial<SearchDraftErrors>;
    }>(),
    { categoriesLoading: false, errors: () => ({}) }
);

const emit = defineEmits<{ "update:modelValue": [value: SearchDraft]; blur: [] }>();

const categoryItems = computed(() => flattenCategoryTree(props.categories).map(category => ({ title: category.path, value: category.id })));
const sectionKindItems = SECTION_KINDS.map(kind => ({ title: kind, value: kind }));

function update<K extends keyof SearchDraft>(key: K, value: SearchDraft[K]) {
    emit("update:modelValue", { ...props.modelValue, [key]: value });
}

function updateText(key: "year_from" | "year_to", value: unknown) {
    update(key, value === null || value === undefined ? "" : String(value));
}
</script>

<template>
    <div class="d-flex flex-column ga-3">
        <div class="d-flex flex-wrap ga-3">
            <v-select
                data-testid="filter-category"
                :model-value="modelValue.category"
                :items="categoryItems"
                :loading="categoriesLoading"
                label="Category"
                clearable
                hide-details
                class="flex-grow-1"
                style="min-width: 220px"
                @update:model-value="value => update('category', (value as string | null) ?? null)"
            />
            <v-select
                data-testid="filter-section-kind"
                :model-value="modelValue.section_kind"
                :items="sectionKindItems"
                label="Section kind"
                clearable
                hide-details
                class="flex-grow-1"
                style="min-width: 180px"
                @update:model-value="value => update('section_kind', (value as SectionKind | null) ?? null)"
            />
        </div>
        <div class="d-flex flex-wrap ga-3">
            <v-text-field
                data-testid="filter-year-from"
                :model-value="modelValue.year_from"
                type="number"
                label="Year from"
                min="1"
                max="9999"
                :error-messages="errors.year_from"
                hide-details="auto"
                style="max-width: 160px"
                @update:model-value="value => updateText('year_from', value)"
                @blur="emit('blur')"
            />
            <v-text-field
                data-testid="filter-year-to"
                :model-value="modelValue.year_to"
                type="number"
                label="Year to"
                min="1"
                max="9999"
                :error-messages="errors.year_to"
                hide-details="auto"
                style="max-width: 160px"
                @update:model-value="value => updateText('year_to', value)"
                @blur="emit('blur')"
            />
            <v-text-field
                data-testid="filter-author"
                :model-value="modelValue.author"
                label="Author"
                helper-text="Case-insensitive name substring"
                hide-details
                class="flex-grow-1"
                style="min-width: 200px"
                @update:model-value="value => update('author', String(value ?? ''))"
                @blur="emit('blur')"
            />
        </div>
        <div class="d-flex flex-wrap ga-3 align-center">
            <v-text-field
                data-testid="filter-paper-id"
                :model-value="modelValue.paper_id"
                label="Paper ID"
                clearable
                hide-details
                class="flex-grow-1"
                style="min-width: 240px"
                @update:model-value="value => update('paper_id', String(value ?? ''))"
                @blur="emit('blur')"
            />
            <v-chip v-if="modelValue.paper_id" size="small" color="secondary" variant="tonal">Paper filter: {{ modelValue.paper_id }}</v-chip>
        </div>
        <div>
            <v-switch
                data-testid="filter-debug"
                :model-value="modelValue.debug"
                label="Show debug details"
                hint="Show per-source ranks, scores and RRF contributions"
                persistent-hint
                hide-details="auto"
                density="compact"
                @update:model-value="value => update('debug', Boolean(value))"
            />
        </div>
    </div>
</template>
