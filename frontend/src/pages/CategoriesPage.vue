<script setup lang="ts">
import { ref } from "vue";
import { useCategories, useCreateCategory } from "@/api/hooks/categories";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";

const { data, isPending, isError, error, refetch } = useCategories();
const newName = ref("");
const { mutateAsync: createCategory, isPending: isCreating } = useCreateCategory();

async function addCategory() {
    const name = newName.value.trim();
    if (!name || isCreating.value) return;
    try {
        await createCategory({ name });
        newName.value = "";
    } catch {
        // API error envelopes are surfaced through the snackbar by useApiMutation.
    }
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-2">Categories</h1>
        <p class="text-medium-emphasis mb-4">Full category tree management and paper assignments arrive in #73.</p>
        <v-card title="Add category" variant="outlined" class="mb-6">
            <v-card-text>
                <form class="d-flex flex-wrap ga-3 align-center" @submit.prevent="addCategory">
                    <v-text-field v-model="newName" label="Category name" hide-details autocomplete="off" class="flex-grow-1" />
                    <v-btn type="submit" color="primary" :loading="isCreating" :disabled="!newName.trim()">Add category</v-btn>
                </form>
            </v-card-text>
        </v-card>
        <v-card title="Category tree" variant="outlined">
            <v-card-text>
                <LoadingState v-if="isPending" label="Loading categories..." />
                <ErrorState v-else-if="isError" :error="error" retryable @retry="refetch()" />
                <EmptyState v-else-if="!data || data.items.length === 0" title="No categories yet" description="Create a category above to organize papers." />
                <v-list v-else density="comfortable">
                    <v-list-item v-for="category in data.items" :key="category.id" :title="category.name" :subtitle="category.description ?? undefined" />
                </v-list>
            </v-card-text>
        </v-card>
    </section>
</template>
