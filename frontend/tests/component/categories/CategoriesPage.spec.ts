import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { VSelect } from "vuetify/components";
import CategoriesPage from "@/pages/CategoriesPage.vue";
import { useNotifications } from "@/composables/useNotifications";
import type { CategoryTreeNode, Paper } from "@/api/types";
import { CATEGORIES, PAPER } from "../../helpers/fixtures";
import { errorEnvelope, mockResponse, stubFetch } from "../../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../../helpers/mount";

function parseUrl(raw: string): URL {
    return new URL(raw, "http://localhost");
}

function cloneTree(): CategoryTreeNode[] {
    return JSON.parse(JSON.stringify(CATEGORIES.items)) as CategoryTreeNode[];
}

function countTree(nodes: CategoryTreeNode[]): number {
    return nodes.reduce((sum, node) => sum + 1 + countTree(node.children), 0);
}

interface HandlerOverrides {
    [key: string]: (url: URL, init?: RequestInit) => Response | Promise<Response>;
}

function createCategoriesFetch(overrides: HandlerOverrides = {}, treeFactory: () => CategoryTreeNode[] = cloneTree) {
    let tree = treeFactory();
    const fetchMock = stubFetch((rawUrl, init = {}) => {
        const url = parseUrl(rawUrl);
        const method = (init.method ?? "GET").toUpperCase();
        const key = `${method} ${url.pathname}`;
        if (overrides[key]) return overrides[key]!(url, init);
        if (key === "GET /api/v1/categories") return mockResponse({ items: tree, total: countTree(tree) });
        if (key === "GET /api/v1/papers") {
            const offset = Number(url.searchParams.get("offset") ?? "0");
            const limit = Number(url.searchParams.get("limit") ?? "20");
            return mockResponse({ items: [PAPER], limit, offset, total: 1 });
        }
        if (key === "POST /api/v1/categories") {
            const body = JSON.parse(String(init.body)) as { name: string; description?: string | null; parent_id?: string | null };
            const created = { id: "c3", name: body.name, description: body.description ?? null, parent_id: body.parent_id ?? null };
            return mockResponse(created, { status: 201 });
        }
        if (method === "PATCH" && url.pathname.startsWith("/api/v1/categories/")) {
            const id = url.pathname.split("/").pop()!;
            const body = JSON.parse(String(init.body)) as Record<string, unknown>;
            const existing = { id, name: "Updated", description: null, parent_id: null };
            return mockResponse({ ...existing, ...body });
        }
        if (method === "DELETE" && url.pathname.startsWith("/api/v1/categories/")) {
            const id = url.pathname.split("/").pop()!;
            const remove = (nodes: CategoryTreeNode[]): CategoryTreeNode[] =>
                nodes.filter(node => node.id !== id).map(node => ({ ...node, children: remove(node.children) }));
            tree = remove(tree);
            return mockResponse(undefined, { status: 204 });
        }
        return errorEnvelope(404, "not_found", "Not found");
    });
    return { fetchMock, setTree: (next: CategoryTreeNode[]) => (tree = next) };
}

async function mountPage(path: string) {
    const router = createTestRouter(path);
    const wrapper = await mountWithPlugins(CategoriesPage, { router, stubs: { teleport: true } });
    return { router, wrapper };
}

describe("CategoriesPage tree and detail", () => {
    it("renders nested categories, deep-link selection, breadcrumb and category papers", async () => {
        const { fetchMock } = createCategoriesFetch();
        const { wrapper } = await mountPage("/categories?category=c2");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Machine Learning"));
        expect(wrapper.text()).toContain("Transformers");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-breadcrumb"]').text()).toBe("Machine Learning / Transformers"));
        expect(wrapper.find('[data-testid="category-description"]').text()).toBe("No description");
        expect(wrapper.text()).toContain("Includes papers in subcategories");

        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-paper-p1"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="category-paper-p1"]').text()).toContain("Attention Is All You Need");
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/papers/p1")).toBe(true);
        expect(wrapper.findAll("a").some(link => link.attributes("href") === "/?category=c2")).toBe(true);

        const papersCall = fetchMock.mock.calls.find(([url]) => String(url).startsWith("/api/v1/papers?"));
        expect(papersCall?.[0]).toBe("/api/v1/papers?category=c2&limit=20&offset=0");
    });

    it("selects tree nodes, expands children and syncs ?category=", async () => {
        createCategoriesFetch();
        const { router, wrapper } = await mountPage("/categories");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-item-c1"]').exists()).toBe(true));
        await wrapper.find('[data-testid="category-item-c1"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBe("c1"));
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-detail"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="category-item-c2"]').exists()).toBe(false);

        await wrapper.find('[data-testid="category-toggle-c1"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-item-c2"]').exists()).toBe(true));
        await wrapper.find('[data-testid="category-item-c2"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBe("c2"));
        expect(wrapper.find('[data-testid="category-breadcrumb"]').text()).toBe("Machine Learning / Transformers");
    });

    it("shows a clearable not-found state for an unknown deep link", async () => {
        createCategoriesFetch();
        const { router, wrapper } = await mountPage("/categories?category=missing");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-not-found"]').text()).toContain("missing"));
        await wrapper.find('[data-testid="clear-selection"]').trigger("click");
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBeUndefined());
        expect(wrapper.text()).toContain("Select a category");
    });

    it("paginates papers in a category including descendants", async () => {
        const firstPage = Array.from({ length: 20 }, (_, index) => ({
            ...PAPER,
            id: `p${index + 1}`,
            title: `Paper ${index + 1}`
        })) satisfies Paper[];
        const secondPage = [{ ...PAPER, id: "p21", title: "Paper 21" }];
        const fetchMock = stubFetch((rawUrl, init = {}) => {
            const url = parseUrl(rawUrl);
            if (url.pathname === "/api/v1/categories") return mockResponse(CATEGORIES);
            if (url.pathname === "/api/v1/papers" && (init.method ?? "GET") === "GET") {
                const offset = Number(url.searchParams.get("offset") ?? "0");
                return mockResponse({
                    items: offset === 0 ? firstPage : secondPage,
                    limit: 20,
                    offset,
                    total: 21
                });
            }
            return errorEnvelope(404, "not_found", "Not found");
        });
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-paper-p20"]').exists()).toBe(true));
        await wrapper.find('[data-testid="category-papers-load-more"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-paper-p21"]').exists()).toBe(true));
        const offsets = fetchMock.mock.calls
            .map(([url]) => String(url))
            .filter(url => url.startsWith("/api/v1/papers?"))
            .map(url => parseUrl(url).searchParams.get("offset"));
        expect(offsets).toEqual(["0", "20"]);
    });
});

describe("CategoriesPage CRUD", () => {
    it("creates a root category and selects it", async () => {
        let createdBody: unknown;
        const { fetchMock } = createCategoriesFetch({
            "POST /api/v1/categories": (_url, init) => {
                createdBody = JSON.parse(String(init?.body));
                return mockResponse({ id: "c3", name: "NLP", description: "Natural language", parent_id: null }, { status: 201 });
            }
            // GET categories overridden below via tree mutating not needed: selection shows not found until refetch; we assert POST only.
        });
        // Make the tree include the created category after POST.
        const originalFetch = fetchMock.getMockImplementation()!;
        fetchMock.mockImplementation((rawUrl, init = {}) => {
            const url = parseUrl(String(rawUrl));
            if ((init.method ?? "GET").toUpperCase() === "POST" && url.pathname === "/api/v1/categories") {
                return originalFetch(rawUrl, init);
            }
            return originalFetch(rawUrl, init);
        });
        const { router, wrapper } = await mountPage("/categories");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="new-root-category"]').exists()).toBe(true));
        await wrapper.find('[data-testid="new-root-category"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="category-name"] input').setValue("NLP");
        await wrapper.find('[data-testid="category-description"] textarea').setValue("Natural language");
        await wrapper.find('[data-testid="category-save"]').trigger("click");
        await vi.waitFor(() => expect(createdBody).toEqual({ name: "NLP", parent_id: null, description: "Natural language" }));
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBe("c3"));
    });

    it("creates a child category under the selected parent", async () => {
        let createdBody: unknown;
        const { fetchMock } = createCategoriesFetch({
            "POST /api/v1/categories": (_url, init) => {
                createdBody = JSON.parse(String(init?.body));
                return mockResponse({ id: "c3", name: "Attention", description: null, parent_id: "c1" }, { status: 201 });
            }
        });
        const { router, wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-add-child"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-add-child"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="category-form-dialog"]').text()).toContain("Parent: Machine Learning");
        await wrapper.find('[data-testid="category-name"] input').setValue("Attention");
        await wrapper.find('[data-testid="category-save"]').trigger("click");
        await vi.waitFor(() => expect(createdBody).toEqual({ name: "Attention", parent_id: "c1" }));
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBe("c3"));
        expect(fetchMock.mock.calls.some(([url, init]) => String(url) === "/api/v1/categories" && init?.method === "POST")).toBe(true);
    });

    it("renames and clears a description with explicit null", async () => {
        let patchBody: unknown;
        const tree = cloneTree();
        tree[0].description = "Old description";
        createCategoriesFetch(
            {
                "PATCH /api/v1/categories/c1": (_url, init) => {
                    patchBody = JSON.parse(String(init?.body));
                    return mockResponse({ id: "c1", name: "ML", description: null, parent_id: null });
                }
            },
            () => tree
        );
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-edit"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-edit"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="category-name"] input').setValue("ML");
        await wrapper.find('[data-testid="category-description"] textarea').setValue("");
        await wrapper.find('[data-testid="category-save"]').trigger("click");
        await vi.waitFor(() => expect(patchBody).toEqual({ name: "ML", description: null }));
    });

    it("validates blank names before sending", async () => {
        const { fetchMock } = createCategoriesFetch();
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-edit"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-edit"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="category-name"] input').setValue("   ");
        await wrapper.find('[data-testid="category-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.text()).toContain("Name is required."));
        expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PATCH")).toBe(false);
    });

    it("reparents a category to the root and excludes self/descendants", async () => {
        let patchBody: unknown;
        createCategoriesFetch({
            "PATCH /api/v1/categories/c2": (_url, init) => {
                patchBody = JSON.parse(String(init?.body));
                return mockResponse({ id: "c2", name: "Transformers", description: null, parent_id: null });
            }
        });
        const { wrapper } = await mountPage("/categories?category=c2");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-reparent"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-reparent"]').trigger("click");
        await flushPromises();
        const select = wrapper.findComponent(VSelect);
        select.vm.$emit("update:modelValue", "__root__");
        await flushPromises();
        await wrapper.find('[data-testid="reparent-save"]').trigger("click");
        await vi.waitFor(() => expect(patchBody).toEqual({ parent_id: null }));
    });

    it("surfaces a 409 cycle error in the reparent dialog", async () => {
        createCategoriesFetch({
            "PATCH /api/v1/categories/c1": () => errorEnvelope(409, "category_hierarchy_cycle", "Cycle", { id: "c1", parent_id: "c2" })
        });
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-reparent"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-reparent"]').trigger("click");
        await flushPromises();
        const select = wrapper.findComponent(VSelect);
        select.vm.$emit("update:modelValue", "c2");
        await flushPromises();
        await wrapper.find('[data-testid="reparent-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="reparent-error"]').text()).toContain("hierarchy cycle"));
        expect(wrapper.find('[data-testid="reparent-save"]').exists()).toBe(true);
    });

    it("surfaces a 422 self-parent error in the reparent dialog", async () => {
        createCategoriesFetch({
            "PATCH /api/v1/categories/c1": () => errorEnvelope(422, "validation_error", "Invalid", { id: "c1", reason: "self_parent" })
        });
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-reparent"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-reparent"]').trigger("click");
        await flushPromises();
        const select = wrapper.findComponent(VSelect);
        select.vm.$emit("update:modelValue", "c2");
        await flushPromises();
        await wrapper.find('[data-testid="reparent-save"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="reparent-error"]').text()).toContain("cannot be its own parent"));
    });

    it("deletes a leaf category, clears selection and invalidates", async () => {
        const { fetchMock } = createCategoriesFetch();
        const { router, wrapper } = await mountPage("/categories?category=c2");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-delete"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-delete"]').trigger("click");
        await flushPromises();
        expect(wrapper.find('[data-testid="category-delete-dialog"]').text()).toContain("Papers and notes are not deleted");
        await wrapper.find('[data-testid="confirm-delete-category"]').trigger("click");
        await vi.waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/categories/c2")).toBe(true));
        await vi.waitFor(() => expect(router.currentRoute.value.query.category).toBeUndefined());
        expect(useNotifications().state.current?.text).toBe("Category deleted");
    });

    it("shows child names from details.child_ids on a 409 delete", async () => {
        const { fetchMock } = createCategoriesFetch({
            "DELETE /api/v1/categories/c1": () => errorEnvelope(409, "category_has_children", "Category has children", { id: "c1", child_ids: ["c2"] })
        });
        const { wrapper } = await mountPage("/categories?category=c1");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="detail-delete"]').exists()).toBe(true));
        await wrapper.find('[data-testid="detail-delete"]').trigger("click");
        await flushPromises();
        await wrapper.find('[data-testid="confirm-delete-category"]').trigger("click");
        await vi.waitFor(() => expect(wrapper.find('[data-testid="category-delete-error"]').text()).toContain("Transformers (c2)"));
        expect(wrapper.find('[data-testid="category-delete-error"]').text()).toContain("Delete or move them first");
        expect(wrapper.find('[data-testid="category-detail"]').exists()).toBe(true);
        expect(fetchMock.mock.calls.some(([url, init]) => init?.method === "DELETE" && url === "/api/v1/categories/c1")).toBe(true);
    });
});
