<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import EmptyState from "@/components/EmptyState.vue";
import ErrorState from "@/components/ErrorState.vue";
import LoadingState from "@/components/LoadingState.vue";
import type { CategoryResponse, CategoryTreeNode } from "@/api/types";
import CategoryDetailPanel from "@/features/categories/components/CategoryDetailPanel.vue";
import CategoryFormDialog from "@/features/categories/components/CategoryFormDialog.vue";
import CategoryReparentDialog from "@/features/categories/components/CategoryReparentDialog.vue";
import CategoryTree from "@/features/categories/components/CategoryTree.vue";
import { describeCategoryMutationError } from "@/features/categories/errors";
import { categoryNameMap, findNode, useCategoriesQuery, useDeleteCategory } from "@/features/categories/hooks";

const route = useRoute();
const router = useRouter();

const categoriesQuery = useCategoriesQuery();
const tree = computed<CategoryTreeNode[]>(() => categoriesQuery.data.value?.items ?? []);

const selectedId = computed<string | null>(() => {
    const raw = route.query.category;
    if (typeof raw === "string") return raw.trim() || null;
    if (Array.isArray(raw)) {
        const first = raw.find(item => typeof item === "string" && item.trim());
        return typeof first === "string" ? first : null;
    }
    return null;
});
const selectedCategory = computed<CategoryTreeNode | null>(() => (selectedId.value ? findNode(tree.value, selectedId.value) : null));
const selectedMissing = computed(() => Boolean(selectedId.value && categoriesQuery.isSuccess.value && !selectedCategory.value));

const formOpen = ref(false);
const formMode = ref<"create" | "edit">("create");
const formCategory = ref<CategoryTreeNode | null>(null);
const formParentId = ref<string | null>(null);
const formParentLabel = ref<string | undefined>(undefined);

const reparentOpen = ref(false);
const reparentCategory = ref<CategoryTreeNode | null>(null);

const deleteOpen = ref(false);
const deleteCategoryNode = ref<CategoryTreeNode | null>(null);
const deleteError = ref("");
const deleteMutation = useDeleteCategory();

function selectCategory(id: string) {
    if (selectedId.value === id) return;
    void router.replace({ path: route.path, query: { ...route.query, category: id } });
}

function clearSelection() {
    const query: Record<string, string> = {};
    for (const [key, value] of Object.entries(route.query)) {
        if (key === "category") continue;
        if (typeof value === "string") query[key] = value;
    }
    void router.replace({ path: route.path, query });
}

function openCreateRoot() {
    formMode.value = "create";
    formCategory.value = null;
    formParentId.value = null;
    formParentLabel.value = undefined;
    formOpen.value = true;
}

function canonicalNode(node: CategoryTreeNode): CategoryTreeNode {
    return findNode(tree.value, node.id) ?? node;
}

function openCreateChild(node: CategoryTreeNode) {
    const target = canonicalNode(node);
    formMode.value = "create";
    formCategory.value = null;
    formParentId.value = target.id;
    formParentLabel.value = target.name;
    formOpen.value = true;
}

function openEdit(node: CategoryTreeNode) {
    const target = canonicalNode(node);
    formMode.value = "edit";
    formCategory.value = target;
    formParentId.value = null;
    formParentLabel.value = undefined;
    formOpen.value = true;
}

function openReparent(node: CategoryTreeNode) {
    reparentCategory.value = canonicalNode(node);
    reparentOpen.value = true;
}

function openDelete(node: CategoryTreeNode) {
    deleteCategoryNode.value = canonicalNode(node);
    deleteError.value = "";
    deleteOpen.value = true;
}

function onFormSaved(category: CategoryResponse) {
    if (formMode.value === "create") {
        void router.replace({ path: route.path, query: { ...route.query, category: category.id } });
    }
}

function onReparentSaved() {
    // The tree refetches and the moved node's ancestors expand automatically.
}

async function confirmDelete() {
    const node = deleteCategoryNode.value;
    if (!node || deleteMutation.isPending.value) return;
    deleteError.value = "";
    try {
        await deleteMutation.mutateAsync(node.id);
        deleteOpen.value = false;
        if (selectedId.value === node.id) clearSelection();
    } catch (error) {
        const described = describeCategoryMutationError(error);
        let message = described.message;
        if (described.kind === "children" && described.childIds && described.childIds.length > 0) {
            const names = categoryNameMap(tree.value);
            const labels = described.childIds.map(id => (names.has(id) ? `${names.get(id)} (${id})` : id));
            message = `This category still has child categories: ${labels.join(", ")}. Delete or move them first.`;
        }
        deleteError.value = message;
    }
}
</script>

<template>
    <section>
        <h1 class="text-h4 mb-4">Categories</h1>

        <v-alert v-if="selectedMissing && selectedId" type="warning" variant="tonal" class="mb-4" data-testid="category-not-found">
            <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                <span
                    >Category not found: <code>{{ selectedId }}</code></span
                >
                <v-btn variant="text" color="warning" data-testid="clear-selection" @click="clearSelection">Clear selection</v-btn>
            </div>
        </v-alert>

        <v-row>
            <v-col cols="12" md="5">
                <v-card variant="outlined">
                    <v-card-title class="d-flex align-center justify-space-between flex-wrap ga-2">
                        <span>Category tree</span>
                        <v-btn color="primary" size="small" prepend-icon="mdi-plus" data-testid="new-root-category" @click="openCreateRoot">
                            New root category
                        </v-btn>
                    </v-card-title>
                    <v-card-text>
                        <LoadingState v-if="categoriesQuery.isPending.value" label="Loading categories..." />
                        <ErrorState
                            v-else-if="categoriesQuery.isError.value"
                            :error="categoriesQuery.error.value"
                            title="Could not load categories"
                            retryable
                            @retry="categoriesQuery.refetch()"
                        />
                        <EmptyState
                            v-else-if="tree.length === 0"
                            title="No categories yet"
                            description="Create a root category to organize papers and notes."
                            icon="mdi-tag-multiple-outline"
                        />
                        <CategoryTree
                            v-else
                            :items="tree"
                            :selected-id="selectedId"
                            @select="selectCategory"
                            @add-child="openCreateChild"
                            @edit="openEdit"
                            @reparent="openReparent"
                            @delete="openDelete"
                        />
                    </v-card-text>
                </v-card>
            </v-col>

            <v-col cols="12" md="7">
                <CategoryDetailPanel
                    v-if="selectedCategory"
                    :category="selectedCategory"
                    :tree="tree"
                    @add-child="openCreateChild"
                    @edit="openEdit"
                    @reparent="openReparent"
                    @delete="openDelete"
                />
                <v-card v-else-if="!selectedMissing" variant="outlined">
                    <v-card-text>
                        <EmptyState
                            title="Select a category"
                            description="Pick a category from the tree to see its papers and manage it, or create a new root category."
                            icon="mdi-tag-outline"
                        />
                    </v-card-text>
                </v-card>
            </v-col>
        </v-row>

        <CategoryFormDialog
            v-model="formOpen"
            :mode="formMode"
            :category="formCategory"
            :parent-id="formParentId"
            :parent-label="formParentLabel"
            @saved="onFormSaved"
        />

        <CategoryReparentDialog v-model="reparentOpen" :category="reparentCategory" :categories="tree" @saved="onReparentSaved" />

        <v-dialog v-model="deleteOpen" max-width="560">
            <v-card title="Delete category" data-testid="category-delete-dialog">
                <v-card-text>
                    <p>
                        Delete “{{ deleteCategoryNode?.name }}”? Only categories without child categories can be deleted. Papers and notes are not deleted; they
                        only lose this category membership.
                    </p>
                    <v-alert v-if="deleteError" type="error" variant="tonal" class="mt-3" data-testid="category-delete-error">{{ deleteError }}</v-alert>
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn variant="text" @click="deleteOpen = false">Cancel</v-btn>
                    <v-btn color="error" :loading="deleteMutation.isPending.value" data-testid="confirm-delete-category" @click="confirmDelete">Delete</v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </section>
</template>
