<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import type { CategoryResponse, CategoryTreeNode, CategoryUpdateRequest } from "@/api/types";
import { useCreateCategory, useUpdateCategory } from "../hooks";
import { describeCategoryMutationError } from "../errors";

const props = withDefaults(
    defineProps<{
        modelValue: boolean;
        mode: "create" | "edit";
        category?: CategoryTreeNode | null;
        parentId?: string | null;
        parentLabel?: string;
    }>(),
    {
        category: null,
        parentId: null,
        parentLabel: undefined
    }
);

const emit = defineEmits<{
    "update:modelValue": [value: boolean];
    saved: [category: CategoryResponse];
}>();

const name = ref("");
const description = ref("");
const fieldErrors = reactive<{ name: string; description: string }>({ name: "", description: "" });
const serverError = ref("");

const createMutation = useCreateCategory();
const updateMutation = useUpdateCategory();
const pending = computed(() => createMutation.isPending.value || updateMutation.isPending.value);

const title = computed(() => {
    if (props.mode === "edit") return "Edit category";
    return props.parentId ? "New child category" : "New root category";
});

function reset() {
    fieldErrors.name = "";
    fieldErrors.description = "";
    serverError.value = "";
    if (props.mode === "edit" && props.category) {
        name.value = props.category.name;
        description.value = props.category.description ?? "";
    } else {
        name.value = "";
        description.value = "";
    }
}

watch(
    () => [props.modelValue, props.mode, props.category] as const,
    ([open]) => {
        if (open) reset();
    },
    { immediate: true }
);

function close() {
    emit("update:modelValue", false);
}

async function save() {
    if (pending.value) return;
    fieldErrors.name = "";
    fieldErrors.description = "";
    serverError.value = "";

    const trimmedName = name.value.trim();
    if (!trimmedName) {
        fieldErrors.name = "Name is required.";
        return;
    }

    try {
        if (props.mode === "create") {
            const payload = {
                name: trimmedName,
                parent_id: props.parentId ?? null,
                ...(description.value.trim() ? { description: description.value.trim() } : {})
            };
            const created = await createMutation.mutateAsync(payload);
            emit("saved", created);
        } else if (props.category) {
            const payload: CategoryUpdateRequest = {};
            if (trimmedName !== props.category.name) payload.name = trimmedName;
            const nextDescription = description.value.trim() ? description.value.trim() : null;
            if (nextDescription !== (props.category.description ?? null)) payload.description = nextDescription;
            if (Object.keys(payload).length === 0) {
                close();
                return;
            }
            const updated = await updateMutation.mutateAsync({ id: props.category.id, body: payload });
            emit("saved", updated);
        }
        close();
    } catch (error) {
        const described = describeCategoryMutationError(error);
        serverError.value = described.message;
        if (described.fieldErrors?.name) fieldErrors.name = described.fieldErrors.name;
        if (described.fieldErrors?.description) fieldErrors.description = described.fieldErrors.description;
    }
}

function onModelValue(value: boolean) {
    if (!value) close();
}
</script>

<template>
    <v-dialog :model-value="modelValue" max-width="560" @update:model-value="onModelValue">
        <v-card :title="title" data-testid="category-form-dialog">
            <v-card-text>
                <p v-if="mode === 'create' && parentId" class="text-body-2 text-medium-emphasis mb-3">Parent: {{ parentLabel || parentId }}</p>
                <v-alert v-if="serverError" type="error" variant="tonal" class="mb-3" data-testid="category-form-error">{{ serverError }}</v-alert>
                <form class="d-flex flex-column ga-3" @submit.prevent="save">
                    <v-text-field
                        v-model="name"
                        label="Name"
                        autocomplete="off"
                        :error-messages="fieldErrors.name"
                        data-testid="category-name"
                        hide-details="auto"
                    />
                    <v-textarea
                        v-model="description"
                        label="Description (optional)"
                        rows="3"
                        auto-grow
                        :error-messages="fieldErrors.description"
                        data-testid="category-description"
                        hide-details="auto"
                    />
                </form>
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn variant="text" :disabled="pending" @click="close">Cancel</v-btn>
                <v-btn color="primary" :loading="pending" data-testid="category-save" @click="save">Save</v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>
