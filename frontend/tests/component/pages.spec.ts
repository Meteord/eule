import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { h } from "vue";
import { RouterView } from "vue-router";
import CategoriesPage from "@/pages/CategoriesPage.vue";
import IngestPage from "@/pages/IngestPage.vue";
import NotFoundPage from "@/pages/NotFoundPage.vue";
import { useNotifications } from "@/composables/useNotifications";
import { emptyCategoryList, errorEnvelope, mockResponse, stubFetch } from "../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../helpers/mount";

describe("CategoriesPage", () => {
    it("renders category states and creates a category", async () => {
        const created = { id: "c2", name: "NLP", description: null, parent_id: null };
        const fetchMock = stubFetch((url, init) => {
            if (url === "/api/v1/categories" && init?.method === "POST") return mockResponse(created, { status: 201 });
            if (url === "/api/v1/categories") {
                return mockResponse({
                    items: [{ id: "c1", name: "Machine Learning", description: null, parent_id: null, children: [] }],
                    total: 1
                });
            }
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(CategoriesPage);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Machine Learning"));

        const input = wrapper.find("input");
        await input.setValue("NLP");
        await wrapper.find("form").trigger("submit");
        await vi.waitFor(() => expect(useNotifications().state.current?.text).toBe("Category created"));
        expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(true);
        expect((input.element as HTMLInputElement).value).toBe("");
        expect(useNotifications().state.current?.color).toBe("success");
    });

    it("shows the API error envelope message in the snackbar on failed create", async () => {
        stubFetch((url, init) => {
            if (url === "/api/v1/categories" && init?.method === "POST") {
                return errorEnvelope(422, "validation_error", "Category name already exists");
            }
            if (url === "/api/v1/categories") return mockResponse(emptyCategoryList());
            return mockResponse({}, { status: 404 });
        });
        const wrapper = await mountWithPlugins(CategoriesPage);
        await vi.waitFor(() => expect(wrapper.text()).toContain("No categories yet"));

        await wrapper.find("input").setValue("Duplicate");
        await wrapper.find("form").trigger("submit");
        await vi.waitFor(() => expect(useNotifications().state.current?.text).toBe("Category name already exists"));
        expect(useNotifications().state.visible).toBe(true);
        expect(useNotifications().state.current?.color).toBe("error");
        expect(wrapper.find("input").element).toHaveProperty("value", "Duplicate");
    });
});

describe("placeholder pages", () => {
    it("renders the ingest page", async () => {
        stubFetch(() => mockResponse({ items: [], limit: 20, offset: 0, total: 0 }));
        const wrapper = await mountWithPlugins(IngestPage);
        await flushPromises();
        expect(wrapper.text()).toContain("Add papers");
        expect(wrapper.text()).toContain("PDF upload");
        expect(wrapper.text()).toContain("Your library");
    });

    it("renders the not-found page", async () => {
        const wrapper = await mountWithPlugins(NotFoundPage);
        expect(wrapper.text()).toContain("Page not found");
        expect(wrapper.text()).toContain("Back to Search");
    });

    it("renders the route placeholder for an unknown path", async () => {
        const router = createTestRouter("/does-not-exist");
        const wrapper = await mountWithPlugins(
            {
                render: () => h(RouterView)
            },
            { router }
        );
        await flushPromises();
        expect(wrapper.text()).toContain("Page not found");
    });
});
