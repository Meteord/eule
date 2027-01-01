import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { h } from "vue";
import { RouterView } from "vue-router";
import CategoriesPage from "@/pages/CategoriesPage.vue";
import IngestPage from "@/pages/IngestPage.vue";
import NotFoundPage from "@/pages/NotFoundPage.vue";
import SearchPage from "@/pages/SearchPage.vue";
import { useNotifications } from "@/composables/useNotifications";
import { emptyCategoryList, emptyPaperList, errorEnvelope, mockResponse, stubFetch } from "../helpers/fetch";
import { createTestRouter, mountWithPlugins } from "../helpers/mount";

const PAPER = {
    id: "p1",
    title: "Attention Is All You Need",
    venue: "NeurIPS",
    year: 2017,
    abstract: null,
    manual_fields: [],
    doi: null,
    arxiv_id: null,
    openalex_id: null,
    zotero_key: null,
    external_ids: {},
    status: "ready",
    source: "arxiv",
    has_pdf: true,
    ingest_error: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    category_ids: [],
    rating: null
};

describe("SearchPage", () => {
    it("renders the loading state while papers are pending", async () => {
        stubFetch(() => new Promise<Response>(() => {}));
        const wrapper = await mountWithPlugins(SearchPage);
        expect(wrapper.text()).toContain("Search");
        expect(wrapper.find('[role="status"]').exists()).toBe(true);
        expect(wrapper.text()).toContain("Loading papers...");
    });

    it("renders the error state and retries on demand", async () => {
        const fetchMock = stubFetch(() => errorEnvelope(500, "internal_error", "Something broke"));
        const wrapper = await mountWithPlugins(SearchPage);
        await vi.waitFor(() => expect(wrapper.text()).toContain("Something broke"));
        expect(wrapper.text()).toContain("Something went wrong");
        const retry = wrapper.findAll("button").find(button => button.text().trim() === "Retry");
        expect(retry).toBeDefined();
        await retry!.trigger("click");
        await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    });

    it("renders the empty state with a link to Ingest", async () => {
        stubFetch(() => mockResponse(emptyPaperList()));
        const router = createTestRouter("/");
        const wrapper = await mountWithPlugins(SearchPage, { router });
        await vi.waitFor(() => expect(wrapper.text()).toContain("No papers yet"));
        const link = wrapper.findAll("a").find(candidate => candidate.text().trim() === "Go to Ingest");
        expect(link).toBeDefined();
        await link!.trigger("click");
        await flushPromises();
        expect(router.currentRoute.value.name).toBe("ingest");
    });

    it("renders recent papers linking to the paper detail route", async () => {
        stubFetch(() => mockResponse({ items: [PAPER], limit: 5, offset: 0, total: 1 }));
        const router = createTestRouter("/");
        const wrapper = await mountWithPlugins(SearchPage, { router });
        await vi.waitFor(() => expect(wrapper.text()).toContain("Attention Is All You Need"));
        const link = wrapper.findAll("a").find(candidate => candidate.text().includes("Attention Is All You Need"));
        expect(link?.attributes("href")).toBe("/papers/p1");
    });
});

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
    it("renders the paper detail placeholder with the route id", async () => {
        const router = createTestRouter("/papers/abc-123");
        const wrapper = await mountWithPlugins(
            {
                render: () => h(RouterView)
            },
            { router }
        );
        expect(wrapper.text()).toContain("Paper");
        expect(wrapper.text()).toContain("abc-123");
    });

    it("renders the ingest page", async () => {
        stubFetch(() => mockResponse(emptyPaperList()));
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
