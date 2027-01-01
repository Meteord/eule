<script setup lang="ts">
import { computed } from "vue";
import type { CategoryTreeNode } from "@/api/types";
import { categoryNameMap } from "@/features/categories/hooks";

const props = defineProps<{
    categoryIds: string[];
    categories: CategoryTreeNode[];
}>();

const names = computed(() => categoryNameMap(props.categories));

const resolved = computed(() =>
    props.categoryIds.map(id => ({
        id,
        label: names.value.get(id) ?? (id.length > 12 ? `${id.slice(0, 8)}…` : id)
    }))
);
</script>

<template>
    <div v-if="resolved.length > 0" class="d-flex flex-wrap ga-2 mt-2" data-testid="category-chips">
        <v-chip v-for="category in resolved" :key="category.id" size="small" variant="tonal" color="secondary">{{ category.label }}</v-chip>
    </div>
</template>
