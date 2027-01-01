<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { CategoryResponse, CategoryTreeNode } from "@/api/types";
import { descendantIds, flattenTree } from "../categoryTree";
import { useUpdateCategory } from "../hooks";
import { describeCategoryMutationError } from "../errors";

const ROOT_VALUE = "__root__";

const props = withDefaults(
    defineProps<{
        modelValue: boolean;
        category: CategoryTreeNode | null;
        categories: CategoryTreeNode[];
    }>(),
    {}
);

const emit = defineEmits<{
    "update:modelValue": [value: boolean];
    saved: [category: CategoryResponse];
}>();

const target = ref<string>(ROOT_VALUE);
const serverError = ref("");
const updateMutation = useUpdateCategory();
const pending = computed(() => updateMutation.isPending.value);

const options = computed(() => {
    if (!props.category) return [{ title: "Top level (no parent)", value: ROOT_VALUE }];
    const excluded = new Set([props.category.id, ...descendantIds(props.category)]);
    const items = flattenTree(props.categories)
        .filter(item => !excluded.has(item.id))
        .map(item => ({ title: item.path, value: item.id }));
    return [{ title: "Top level (no parent)", value: ROOT_VALUE }, ...items];
});

watch(
    () => [props.modelValue, props.category] as const,
    ([open]) => {
        if (open && props.category) {
            target.value = props.category.parent_id ?? ROOT_VALUE;
            serverError.value = "";
        }
    },
    { immediate: true }
);

function close() {
    emit("update:modelValue", false);
}

async function save() {
    if (!props.category || pending.value) return;
    serverError.value = "";
    const parentId = target.value === ROOT_VALUE ? null : target.value;
    if (parentId === props.category.parent_id) {
        close();
        return;
    }
    try {
        const updated = await updateMutation.mutateAsync({
            id: props.category.id,
            body: { parent_id: parentId }
        });
        emit("saved", updated);
        close();
    } catch (error) {
        serverError.value = describeCategoryMutationError(error).message;
    }
}

function onModelValue(value: boolean) {
    if (!value) close();
}
</script>

<template>
    <v-dialog :model-value="modelValue" max-width="560" @update:model-value="onModelValue">
        <v-card title="Move category" data-testid="category-reparent-dialog">
            <v-card-text>
                <p class="text-body-2 mb-3">Choose a new parent for “{{ category?.name }}”. Self and descendant categories are excluded.</p>
                <v-alert v-if="serverError" type="error" variant="tonal" class="mb-3" data-testid="reparent-error">{{ serverError }}</v-alert>
                <v-select v-model="target" :items="options" label="Parent category" data-testid="reparent-target" hide-details />
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn variant="text" :disabled="pending" @click="close">Cancel</v-btn>
                <v-btn color="primary" :loading="pending" data-testid="reparent-save" @click="save">Move</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>
