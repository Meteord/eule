<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { CategoryTreeNode } from "@/api/types";
import { descendantIds } from "../categoryTree";

const props = defineProps<{
    node: CategoryTreeNode;
    selectedId: string | null;
    depth?: number;
}>();

const emit = defineEmits<{
    select: [id: string];
    addChild: [node: CategoryTreeNode];
    edit: [node: CategoryTreeNode];
    reparent: [node: CategoryTreeNode];
    delete: [node: CategoryTreeNode];
}>();

const hasChildren = computed(() => props.node.children.length > 0);
const containsSelection = computed(() => Boolean(props.selectedId && descendantIds(props.node).includes(props.selectedId)));
const expanded = ref(containsSelection.value);

watch(containsSelection, value => {
    if (value) expanded.value = true;
});

function toggle() {
    expanded.value = !expanded.value;
}

function select() {
    emit("select", props.node.id);
}
</script>

<template>
    <div :data-testid="`category-node-${node.id}`">
        <v-list-item :active="selectedId === node.id" :data-testid="`category-item-${node.id}`" class="category-list-item" @click="select">
            <template v-if="hasChildren" #prepend>
                <v-btn
                    icon
                    size="x-small"
                    variant="text"
                    :aria-label="expanded ? `Collapse ${node.name}` : `Expand ${node.name}`"
                    :aria-expanded="expanded"
                    :data-testid="`category-toggle-${node.id}`"
                    @click.stop="toggle"
                >
                    <v-icon>{{ expanded ? "mdi-chevron-down" : "mdi-chevron-right" }}</v-icon>
                </v-btn>
            </template>
            <template #title>
                <span :style="{ paddingLeft: `${(depth ?? 0) * 4}px` }">{{ node.name }}</span>
            </template>
            <template #subtitle>
                <span v-if="node.description">{{ node.description }}</span>
            </template>
            <template #append>
                <div class="d-flex align-center ga-0">
                    <v-btn
                        icon
                        size="x-small"
                        variant="text"
                        :aria-label="`Add child to ${node.name}`"
                        :data-testid="`category-add-${node.id}`"
                        @click.stop="emit('addChild', node)"
                    >
                        <v-icon>mdi-plus</v-icon>
                    </v-btn>
                    <v-btn
                        icon
                        size="x-small"
                        variant="text"
                        :aria-label="`Edit ${node.name}`"
                        :data-testid="`category-edit-${node.id}`"
                        @click.stop="emit('edit', node)"
                    >
                        <v-icon>mdi-pencil</v-icon>
                    </v-btn>
                    <v-btn
                        icon
                        size="x-small"
                        variant="text"
                        :aria-label="`Move ${node.name}`"
                        :data-testid="`category-reparent-${node.id}`"
                        @click.stop="emit('reparent', node)"
                    >
                        <v-icon>mdi-folder-move</v-icon>
                    </v-btn>
                    <v-btn
                        icon
                        size="x-small"
                        variant="text"
                        :aria-label="`Delete ${node.name}`"
                        :data-testid="`category-delete-${node.id}`"
                        @click.stop="emit('delete', node)"
                    >
                        <v-icon>mdi-delete</v-icon>
                    </v-btn>
                </div>
            </template>
        </v-list-item>

        <div v-if="hasChildren && expanded">
            <CategoryTreeNodeItem
                v-for="child in node.children"
                :key="child.id"
                :node="child"
                :selected-id="selectedId"
                :depth="(depth ?? 0) + 1"
                @select="id => emit('select', id)"
                @add-child="value => emit('addChild', value)"
                @edit="value => emit('edit', value)"
                @reparent="value => emit('reparent', value)"
                @delete="value => emit('delete', value)"
            />
        </div>
    </div>
</template>

<style scoped>
.category-list-item {
    cursor: pointer;
}
</style>
