<script setup lang="ts">
import { computed, ref } from "vue";
import type { CategoryTreeNode } from "@/api/types";
import CategoryTreeNodeItem from "./CategoryTreeNodeItem.vue";

const props = defineProps<{
    items: CategoryTreeNode[];
    selectedId: string | null;
}>();

const emit = defineEmits<{
    select: [id: string];
    addChild: [node: CategoryTreeNode];
    edit: [node: CategoryTreeNode];
    reparent: [node: CategoryTreeNode];
    delete: [node: CategoryTreeNode];
}>();

const filter = ref("");

function filterNodes(nodes: CategoryTreeNode[], query: string): CategoryTreeNode[] {
    const result: CategoryTreeNode[] = [];
    for (const node of nodes) {
        const children = filterNodes(node.children, query);
        const matches = !query || node.name.toLowerCase().includes(query) || (node.description ?? "").toLowerCase().includes(query);
        if (matches || children.length > 0) {
            result.push({ ...node, children });
        }
    }
    return result;
}

const visibleItems = computed(() => {
    const query = filter.value.trim().toLowerCase();
    return query ? filterNodes(props.items, query) : props.items;
});
</script>

<template>
    <div data-testid="category-tree">
        <v-text-field
            v-model="filter"
            label="Filter categories"
            prepend-inner-icon="mdi-magnify"
            clearable
            hide-details
            density="compact"
            class="mb-2"
            data-testid="category-filter"
        />
        <div v-if="filter.trim() && visibleItems.length === 0" class="text-body-2 text-medium-emphasis pa-2">No matching categories.</div>
        <v-list v-else-if="visibleItems.length > 0" density="comfortable" class="pt-0">
            <CategoryTreeNodeItem
                v-for="node in visibleItems"
                :key="node.id"
                :node="node"
                :selected-id="selectedId"
                @select="id => emit('select', id)"
                @add-child="value => emit('addChild', value)"
                @edit="value => emit('edit', value)"
                @reparent="value => emit('reparent', value)"
                @delete="value => emit('delete', value)"
            />
        </v-list>
    </div>
</template>
